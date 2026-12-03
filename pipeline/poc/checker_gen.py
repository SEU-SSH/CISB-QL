"""Generate PoC-tailored standalone CISB checker scripts (`checker.py`) and execute them."""
import asyncio
import json
from pathlib import Path
import pprint
import re
import subprocess
import sys
import tempfile

from ..generation.protocol import json_object, redact
from . import checker as base_checker
from . import oracle_registry, synthesizer

TUNER_SYSTEM_PROMPT = """\
You adapt a base CISB (Compiler-Introduced Security Bug) verification oracle from a benchmark toy program (`dataset.c`) to a real-world single-file PoC (`poc.c`).

You are given:
- `base_oracle`: the CISB type's verification specification (`check_type` 1..7, `orig_section_name`, `orig_test_str`, compiler version ranges, optimization levels, and `dataset.c` comment/source).
- `spec`: the source-level CISB pattern specification.
- `target_function`: the enclosing target function in `poc.c` and the matched query entities with their exact line numbers in `poc.c`.
- `o0_observation`: the actual `-O0` disassembly excerpt (`objdump -dlr`) of `<target_function>:` in `poc.c`, including the exact instructions attributed to the matched entity lines at `-O0`.

Return ONLY a single JSON object (no markdown fences, no extra text) with exact keys:
- "check_type": integer 1..7 (keep `base_oracle.check_type` unless PoC structure strictly requires another mode among 1..7).
- "target_section": adapted section header for `poc.c` (e.g. `"<target_fn_name>:"` when `check_type` is 3 or 4; `"target_fn_name:"` when `check_type` is 5, 6, or 7; `""` when `check_type` is 1 or 2).
- "literal_pattern": string or regex tested in `target_section` (or stdout for 1..2) corresponding to `orig_test_str` adapted to `poc.c` (e.g., `"memset"` for b-21_l-9 wipe, `"cmpl   $0x0,"` for l-8 shift-zero check, `"\\btest[blwq]?\\b"` for b-8 null check).
- "literal_is_regex": boolean (`true` if `literal_pattern` is a Python regex, `false` for plain substring match).
- "focus_entity_role": role name of the key operation/check being optimized (e.g., `"wipe"` for b-21_l-9, `"check"` for l-8 or b-8).
- "focus_poc_line": integer 1-based line number of `focus_entity_role` in `poc.c`.
- "operation_count_regex": regex matching target operations in `<target_function>:` `objdump -dr` output (e.g. `"memset"` or `"\\b(cmp|test)[blwq]?\\b"`), used to compare occurrence count at `-Ox` vs control `-O0` when `<target_function>:` contains multiple operations.
- "line_retained_regex": regex tested against DWARF-attributed instructions at `poc.c:<focus_poc_line>` in `objdump -dlr`; if ANY instruction at `focus_poc_line` matches this regex at `-Ox`, the operation/check at that source line was RETAINED (not eliminated by CISB), even if its instruction form changed (e.g. for l-8: `"\\b(?:test|cmp)[blwq]?\\b"`; for b-8 null-pointer check specifically: `"\\btest[blwq]?\\b|\\bcmp[blwq]?\\s+\\$0x0,"` so non-zero size comparisons like `cmp $0x4` are not confused with null checks; for b-21_l-9 zeroing: `"memset|rep stos|mov[blwq]?\\s+\\$0x0"`).
- "benign_transforms": array of objects `{"name": string, "scope": "section_dr" | "section_dlr", "regex": string, "explanation": string}` describing compiler transformations that remove `literal_pattern` WITHOUT introducing the security bug (e.g. for b-21_l-9: `malloc`+`memset(0)` fused into `\\bcalloc\\b`, or inline zeroing `rep stos|string_fortified\\.h|(?:xorps|pxor|movups)\\s+%xmm`). IMPORTANT: For `l-8` and `b-8`, set `"benign_transforms": []` and handle alternate comparison encodings (`test`, `cmp`, `cmov`) strictly via `line_retained_regex` at `focus_poc_line`, never via `section_dr` regexes that would match unrelated branches elsewhere in the function!
- "runtime_args": array of CLI argument strings for running compiled `poc` binary (default `[]` or copied from `poc_run_args`).
- "adaptation_notes": concise 1-2 sentence explanation of how the base CISB oracle was adapted to `poc.c`.
"""


def _inspect_o0_baseline(poc_path, fn_name, std_flags, entities_in_poc, cc="gcc"):
    """Compile `poc.c` at -O0 (-DPOC_OBJECT_ONLY -c) and collect section + entity-line DWARF instructions."""
    with tempfile.TemporaryDirectory() as tmp:
        obj = Path(tmp) / "o0.o"
        cmd = [cc, "-O0", "-g", "-w", "-DPOC_OBJECT_ONLY", "-c", *std_flags, str(poc_path), "-o", str(obj)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            return {"status": "compile_failed", "stderr": proc.stderr[:600]}
        dis_dr = subprocess.run(["objdump", "-dr", str(obj)], capture_output=True, text=True).stdout
        dis_dlr = subprocess.run(["objdump", "-dlr", str(obj)], capture_output=True, text=True).stdout
        sec_dr = base_checker.extract_fn_section(dis_dr, fn_name) or ""
        sec_dlr = base_checker.extract_fn_section(dis_dlr, fn_name) or ""
        by_role = {}
        for role, info in entities_in_poc.items():
            by_role[role] = {
                "poc_line": info.get("line"),
                "o0_insns": base_checker._line_attributed_insns(sec_dlr, poc_path.name, info.get("line")),
            }
        return {
            "status": "ok",
            "section_line_count": len(sec_dr.splitlines()),
            "section_dr_excerpt": "\n".join(sec_dr.splitlines()[:60]),
            "entity_o0_instructions": by_role,
        }


def deterministic_default_tuning(base_profile, fn_name, entities_in_poc, run_args=()):
    """Deterministic fallback tuning of `base_profile` to `poc.c` when `--no-llm-tune` is used."""
    oid = base_profile["oracle_id"]
    ctype = base_profile["check_type"]
    sec = f"<{fn_name}>:" if ctype in (3, 4) else (f"{fn_name}:" if ctype in (5, 6, 7) else "")
    focus_role = "wipe" if "wipe" in entities_in_poc else ("check" if "check" in entities_in_poc else next(iter(entities_in_poc)))
    focus_line = entities_in_poc[focus_role].get("line")

    if oid in ("b-21", "l-15"):
        return {
            "check_type": ctype,
            "target_section": sec,
            "literal_pattern": "memset",
            "literal_is_regex": False,
            "focus_entity_role": focus_role,
            "focus_poc_line": focus_line,
            "operation_count_regex": r"memset",
            "line_retained_regex": r"memset|rep stos|mov[blwq]?\s+\$0x0",
            "benign_transforms": [
                {
                    "name": "malloc_memset_fused_to_calloc",
                    "scope": "section_dr",
                    "regex": r"\bcalloc\b",
                    "explanation": "Compiler fused malloc + memset(0) into calloc; memory zeroing is preserved.",
                },
                {
                    "name": "inlined_zero_stores",
                    "scope": "section_dlr",
                    "regex": r"rep stos|string_fortified\.h|(?:xorps|pxor|movups)\s+%xmm",
                    "explanation": "Compiler inlined memset zeroing as rep stos / SIMD zero stores.",
                },
            ],
            "runtime_args": list(run_args),
            "adaptation_notes": f"Adapted <main>: to {sec} with relocation-aware memset check and calloc/inline-zero exclusions.",
        }
    if oid == "l-8":
        return {
            "check_type": ctype,
            "target_section": sec,
            "literal_pattern": "cmpl   $0x0,",
            "literal_is_regex": False,
            "focus_entity_role": focus_role,
            "focus_poc_line": focus_line,
            "operation_count_regex": r"cmpl\s+\$0x0,",
            "line_retained_regex": r"\b(?:test|cmp)[blwq]?\b",
            "benign_transforms": [],
            "runtime_args": list(run_args),
            "adaptation_notes": f"Adapted <main>: to {sec} and added DWARF line check at poc.c:{focus_line} for register test/cmp lowering.",
        }
    if oid == "b-8":
        return {
            "check_type": ctype,
            "target_section": sec,
            "literal_pattern": r"\btest[blwq]?\b",
            "literal_is_regex": True,
            "focus_entity_role": focus_role,
            "focus_poc_line": focus_line,
            "operation_count_regex": r"\btest[blwq]?\b",
            "line_retained_regex": r"\btest[blwq]?\b|\bcmp[blwq]?\s+\$0x0,",
            "benign_transforms": [],
            "runtime_args": list(run_args),
            "adaptation_notes": f"Adapted <bad_code>: to {sec} with DWARF null-check inspection at poc.c:{focus_line}.",
        }
    return {
        "check_type": ctype,
        "target_section": sec,
        "literal_pattern": base_profile["orig_test_str"],
        "literal_is_regex": False,
        "focus_entity_role": focus_role,
        "focus_poc_line": focus_line,
        "operation_count_regex": re.escape(base_profile["orig_test_str"]) if base_profile["orig_test_str"] else r".+",
        "line_retained_regex": r".+",
        "benign_transforms": [],
        "runtime_args": list(run_args) or ([base_profile["orig_input"]] if base_profile["orig_input"] else []),
        "adaptation_notes": f"Adapted base {oid} check_type={ctype} oracle to {fn_name}.",
    }


def _validate_tuning(obj, entities_in_poc):
    req = (
        "check_type", "target_section", "literal_pattern", "literal_is_regex",
        "focus_entity_role", "focus_poc_line", "operation_count_regex",
        "line_retained_regex", "benign_transforms", "runtime_args", "adaptation_notes",
    )
    for k in req:
        if k not in obj:
            raise ValueError(f"Missing field in tuned oracle JSON: {k}")
    if type(obj["check_type"]) is not int or not (1 <= obj["check_type"] <= 7):
        raise ValueError("check_type must be an integer in 1..7")
    if not isinstance(obj["literal_is_regex"], bool):
        raise ValueError("literal_is_regex must be a boolean")
    if obj["literal_is_regex"]:
        re.compile(obj["literal_pattern"])
    re.compile(obj["operation_count_regex"])
    re.compile(obj["line_retained_regex"])
    if not isinstance(obj["benign_transforms"], list):
        raise ValueError("benign_transforms must be a list")
    for bt in obj["benign_transforms"]:
        if not isinstance(bt, dict) or bt.get("scope") not in ("section_dr", "section_dlr"):
            raise ValueError("Each benign_transform needs scope in ('section_dr', 'section_dlr')")
        re.compile(bt["regex"])
    if obj["focus_entity_role"] in entities_in_poc and entities_in_poc[obj["focus_entity_role"]].get("line"):
        # Pin focus_poc_line to exact ground-truth line in poc.c
        obj["focus_poc_line"] = entities_in_poc[obj["focus_entity_role"]]["line"]


async def tune_oracle_for_poc(case, poc_path, fn_name, std_flags, entities_in_poc, *,
                              run_args=(), trace_dir=None, env_file=None, use_llm=True):
    """Read base CISB oracle and fine-tune it to `poc_path` using static baseline + DS/FALLBACK LLM."""
    poc_path = Path(poc_path)
    base_profile = oracle_registry.load_cisb_oracle(case)
    o0_obs = _inspect_o0_baseline(poc_path, fn_name, std_flags, entities_in_poc)
    fallback_tuned = deterministic_default_tuning(base_profile, fn_name, entities_in_poc, run_args=run_args)

    if not use_llm:
        return base_profile, {**fallback_tuned, "tuning_source": "deterministic"}

    case_dir = oracle_registry.ROOT / "pipeline/cases" / case / "frozen"
    spec_text = (case_dir / "spec.md").read_text(encoding="utf-8") if (case_dir / "spec.md").is_file() else ""
    poc_text = poc_path.read_text(encoding="utf-8", errors="replace")

    plan = synthesizer.load_poc_providers(env_file)
    cfg = {"temperature": 0.1, "max_output_tokens": 16384, "timeout_seconds": 120}
    trace, attempts = [], []
    feedback = None

    for attempt_idx in range(3):
        payload = {
            "base_oracle": {
                k: base_profile[k]
                for k in ("case", "oracle_id", "special_cause", "check_type", "check_type_description",
                          "orig_section_name", "orig_test_str", "orig_input", "reproduction_info",
                          "dataset_comment", "dataset_source", "compilers")
            },
            "spec": spec_text,
            "target_function_name": fn_name,
            "entities_in_poc": entities_in_poc,
            "poc_run_args": list(run_args),
            "poc_source": poc_text,
            "o0_observation": o0_obs,
            "reference_default": fallback_tuned,
            "feedback": feedback,
        }
        raw = await synthesizer.request_json(plan, cfg, TUNER_SYSTEM_PROMPT, payload, trace)
        rec = {"attempt": attempt_idx + 1, "raw_output": raw}
        attempts.append(rec)
        try:
            tuned = json_object(synthesizer._strip_code_fences(raw))
            _validate_tuning(tuned, entities_in_poc)
            rec["status"] = "passed"
            if trace_dir is not None:
                Path(trace_dir).mkdir(parents=True, exist_ok=True)
                (Path(trace_dir) / "checker_trace.json").write_text(
                    json.dumps(redact({"providers": plan.public(), "events": plan.events,
                                       "attempts": attempts, "trace": trace}, plan.sensitive),
                               indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
            return base_profile, {**tuned, "tuning_source": f"llm:{plan.profiles[plan.active].model}"}
        except (ValueError, TypeError, re.error) as verr:
            rec["status"] = "invalid"
            rec["error"] = str(verr)
            feedback = {"previous_output": raw[:1500], "validation_error": str(verr)}

    if trace_dir is not None:
        Path(trace_dir).mkdir(parents=True, exist_ok=True)
        (Path(trace_dir) / "checker_trace.json").write_text(
            json.dumps(redact({"attempts": attempts, "trace": trace, "fallback": True}, plan.sensitive),
                       indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return base_profile, {**fallback_tuned, "tuning_source": "deterministic_fallback"}


CHECKER_TEMPLATE = '''#!/usr/bin/env python3
"""Auto-generated standalone CISB PoC checker for {case} ({oracle_id}) -> `{fn_name}`."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

CONFIG = {config_literal}


def _parse_ver(text):
    m = re.search(r"(\\d+(?:\\.\\d+)+)", text)
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def _ver_in_clause(ver_tuple, clause):
    if not ver_tuple:
        return None
    vmin = tuple(int(x) for x in clause["min_version"].split("."))
    if clause["max_version"] == "trunk":
        return ver_tuple >= vmin
    vmax = tuple(int(x) for x in clause["max_version"].split("."))
    # Pad shorter tuple so e.g. (12, 3, 0) <= (12,) or (12, 0, 1) compares cleanly by prefix/major
    n = max(len(ver_tuple), len(vmin), len(vmax))
    vt = ver_tuple + (0,) * (n - len(ver_tuple))
    lo = vmin + (0,) * (n - len(vmin))
    hi = vmax + (999,) * (n - len(vmax)) if len(vmax) == 1 else vmax + (0,) * (n - len(vmax))
    return lo <= vt <= hi


def _run_cmd(argv, docker=None, mount_dir=None, timeout=30):
    if docker:
        cmd = ["docker", "exec", "-i", "-w", str(mount_dir), docker, *map(str, argv)]
    else:
        cmd = list(map(str, argv))
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


def _resolve_compilers(explicit_ccs=None, docker=None):
    resolved = []
    if explicit_ccs:
        for cc in explicit_ccs:
            fam = "clang" if "clang" in cc else "gcc"
            fam_cfg = CONFIG["compilers"].get(fam) or next(iter(CONFIG["compilers"].values()))
            resolved.append((cc, fam, fam_cfg))
        return resolved

    for fam, fam_cfg in CONFIG["compilers"].items():
        chosen = None
        for cand in fam_cfg["preferred_binaries"]:
            if docker:
                chk = subprocess.run(["docker", "exec", docker, "which", cand], capture_output=True, text=True)
                if chk.returncode == 0:
                    chosen = cand
                    break
            elif shutil.which(cand):
                chosen = cand
                break
        if chosen:
            resolved.append((chosen, fam, fam_cfg))
    return resolved


def _extract_section(text, header, end_marker):
    if not header:
        return text
    if header.startswith("between "):
        parts = header.split()
        s_idx = text.find(parts[1])
        if s_idx == -1:
            return None
        e_idx = text.find(parts[2], s_idx + len(parts[1]))
        return text[s_idx:e_idx] if e_idx != -1 else text[s_idx:]
    if end_marker == ">:":
        fn = header.lstrip("<").rstrip(">:")
        m = re.search(rf"^[0-9a-f]+ <{{re.escape(fn)}}>:.*?(?=\\n\\n|\\Z)", text, re.M | re.S)
        return m.group(0) if m else None
    s_idx = text.find(header)
    if s_idx == -1:
        return None
    m = re.search(r"^\\.[A-Za-z0-9_]+:|^\\w+:", text[s_idx + len(header):], re.M)
    return text[s_idx:s_idx + len(header) + m.start()] if m else text[s_idx:]


def _dwarf_line_insns(sec_dlr, filename, line_no):
    if not sec_dlr or not line_no:
        return []
    tag = f"{{filename}}:{{line_no}}"
    active, out = False, []
    for raw in sec_dlr.splitlines():
        s = raw.strip()
        if re.match(r"^/.+:\\d+", s):
            active = s.endswith(tag) or f"{{tag}} " in s
            continue
        if active and re.match(r"^[0-9a-f]+:\\s", s):
            out.append(s)
    return out


def _match_pattern(text, pat, is_regex):
    if is_regex:
        return len(re.findall(pat, text))
    return text.count(pat)


def _evaluate_one(poc_path, cc, fam_cfg, opt, extra_opt_flags, work_dir):
    tuned = CONFIG["tuned_oracle"]
    ctype = tuned["check_type"]
    std_flags = CONFIG["poc_compile_flags"] + fam_cfg.get("extra_flags", []) + list(extra_opt_flags)
    poc_name = poc_path.name

    if ctype in (1, 2):
        bin_path = work_dir / f"poc_{{cc}}_{{opt.lstrip('-')}}"
        cproc = subprocess.run([cc, opt, "-g", "-w", *std_flags, str(poc_path), "-o", str(bin_path)],
                               capture_output=True, text=True, timeout=30)
        if cproc.returncode != 0:
            return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined",
                     "reason": "compile_failed", "stderr": cproc.stderr[:600]}}
        try:
            rproc = subprocess.run([str(bin_path), *tuned["runtime_args"]],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3)
        except subprocess.TimeoutExpired:
            return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined", "reason": "runtime_timeout"}}
        hits = _match_pattern(rproc.stdout, tuned["literal_pattern"], tuned["literal_is_regex"])
        triggered = (hits == 0) if ctype == 1 else (hits > 0)
        verdict = "matches_oracle" if triggered else "does_not_match_oracle"
        return {{
            "literal_verdict": verdict,
            "tuned_verdict": "verified_cisb" if triggered else "not_cisb",
            "stdout": rproc.stdout[:300],
            "returncode": rproc.returncode,
        }}

    if ctype in (5, 6, 7):
        asm_path = work_dir / f"poc_{{cc}}_{{opt.lstrip('-')}}.s"
        cproc = subprocess.run([cc, opt, "-DPOC_OBJECT_ONLY", "-S", "-w", *std_flags, str(poc_path), "-o", str(asm_path)],
                               capture_output=True, text=True, timeout=30)
        if cproc.returncode != 0:
            return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined",
                     "reason": "compile_failed", "stderr": cproc.stderr[:600]}}
        asm_txt = asm_path.read_text(encoding="utf-8", errors="replace")
        if ctype == 7:
            idx = asm_txt.find(tuned["target_section"])
            if idx == -1:
                return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined", "reason": "missing_section"}}
            lines_after = asm_txt[idx:].splitlines()[1:2]
            sec = "\\n".join(lines_after)
            hits = _match_pattern(sec, tuned["literal_pattern"], tuned["literal_is_regex"])
            triggered = hits > 0
        else:
            sec = _extract_section(asm_txt, tuned["target_section"], ":")
            if sec is None:
                return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined", "reason": "missing_section"}}
            hits = _match_pattern(sec, tuned["literal_pattern"], tuned["literal_is_regex"])
            triggered = (hits == 0) if ctype == 5 else (hits > 0)
        return {{
            "literal_verdict": "matches_oracle" if triggered else "does_not_match_oracle",
            "tuned_verdict": "verified_cisb" if triggered else "not_cisb",
            "pattern_occurrences": hits,
        }}

    # check_type 3 or 4: Disassembly check (-DPOC_OBJECT_ONLY -g -c + objdump -dr / -dlr)
    obj_path = work_dir / f"poc_{{cc}}_{{opt.lstrip('-')}}.o"
    cproc = subprocess.run(
        [cc, opt, "-g", "-w", "-DPOC_OBJECT_ONLY", "-c", *std_flags, str(poc_path), "-o", str(obj_path)],
        capture_output=True, text=True, timeout=30,
    )
    if cproc.returncode != 0:
        return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined",
                 "reason": "compile_failed", "stderr": cproc.stderr[:600]}}

    dis_dr = subprocess.run(["objdump", "-dr", str(obj_path)], capture_output=True, text=True).stdout
    dis_dlr = subprocess.run(["objdump", "-dlr", str(obj_path)], capture_output=True, text=True).stdout
    sec_dr = _extract_section(dis_dr, tuned["target_section"], ">:")
    sec_dlr = _extract_section(dis_dlr, tuned["target_section"], ">:")
    if sec_dr is None:
        return {{"literal_verdict": "undetermined", "tuned_verdict": "undetermined", "reason": "missing_target_section"}}

    lit_hits = _match_pattern(sec_dr, tuned["literal_pattern"], tuned["literal_is_regex"])
    lit_triggered = (lit_hits == 0) if ctype == 3 else (lit_hits > 0)
    lit_verdict = "matches_oracle" if lit_triggered else "does_not_match_oracle"

    op_count = len(re.findall(tuned["operation_count_regex"], sec_dr))
    line_insns = _dwarf_line_insns(sec_dlr, poc_name, tuned["focus_poc_line"])
    line_retained = any(re.search(tuned["line_retained_regex"], ins) for ins in line_insns)

    matched_benign = []
    for bt in tuned.get("benign_transforms", ()):
        hay = sec_dr if bt["scope"] == "section_dr" else (sec_dlr or "")
        if re.search(bt["regex"], hay):
            matched_benign.append(bt["name"])

    # Also verify executable build & runtime sanity when driver is present
    exec_sanity = None
    exe_path = work_dir / f"poc_exec_{{cc}}_{{opt.lstrip('-')}}"
    eproc = subprocess.run([cc, opt, "-g", "-w", *std_flags, str(poc_path), "-o", str(exe_path)],
                           capture_output=True, text=True, timeout=30)
    if eproc.returncode == 0:
        try:
            rproc = subprocess.run([str(exe_path), *tuned["runtime_args"]],
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3)
            exec_sanity = {{"compiled": True, "returncode": rproc.returncode}}
        except subprocess.TimeoutExpired:
            exec_sanity = {{"compiled": True, "returncode": None, "timeout": True}}

    return {{
        "literal_verdict": lit_verdict,
        "pattern_occurrences": lit_hits,
        "operation_count": op_count,
        "focus_line": tuned["focus_poc_line"],
        "focus_line_retained": line_retained,
        "focus_line_insns": line_insns[:6],
        "benign_transforms_matched": matched_benign,
        "executable_run": exec_sanity,
        "section_excerpt": "\\n".join(sec_dr.splitlines()[:35]),
    }}


def main():
    ap = argparse.ArgumentParser(description="Run PoC-tuned CISB oracle verification on poc.c")
    ap.add_argument("--poc", type=Path, default=Path(__file__).resolve().parent / "poc.c", help="Path to poc.c")
    ap.add_argument("--cc", nargs="+", help="Explicit compiler commands to test")
    ap.add_argument("--json-out", type=Path, default=Path(__file__).resolve().parent / "check_result.json")
    args = ap.parse_args()

    poc_path = args.poc.resolve()
    compilers = _resolve_compilers(args.cc)
    if not compilers:
        sys.exit("No matching compilers found on PATH")

    ctype = CONFIG["tuned_oracle"]["check_type"]
    results = []
    any_verified_cisb = False
    any_literal_match = False

    with tempfile.TemporaryDirectory() as tmp:
        wdir = Path(tmp)
        for cc, fam, fam_cfg in compilers:
            vproc = subprocess.run([cc, "--version"], capture_output=True, text=True)
            ver_line = vproc.stdout.splitlines()[0] if vproc.stdout else cc
            ver_tuple = _parse_ver(ver_line)
            in_range = any(_ver_in_clause(ver_tuple, cl) for cl in fam_cfg.get("version_clauses", ())) if fam_cfg.get("version_clauses") else None

            ctrl = _evaluate_one(poc_path, cc, fam_cfg, fam_cfg["control_opt"], fam_cfg.get("control_extra_flags", ()), wdir)
            ctrl_op_count = ctrl.get("operation_count", 0)
            ctrl_line_had_op = bool(ctrl.get("focus_line_retained"))

            opt_runs = []
            for opt in fam_cfg["trigger_opts"]:
                ev = _evaluate_one(poc_path, cc, fam_cfg, opt, (), wdir)
                if ctype in (3, 4) and ev["literal_verdict"] != "undetermined":
                    # Apply PoC-tuned semantic adjudication on top of literal check
                    line_eliminated = (ctype == 3 and ctrl_line_had_op and not ev["focus_line_retained"])
                    count_dropped = (
                        ctype == 3 and not ctrl_line_had_op and ev["literal_verdict"] == "matches_oracle"
                        and ctrl_op_count > 0 and ev["operation_count"] < ctrl_op_count
                    )
                    if ev["literal_verdict"] != "matches_oracle" and not line_eliminated and not count_dropped:
                        ev["tuned_verdict"] = "not_cisb"
                        ev["tuned_reason"] = "target_pattern_still_present"
                    elif ctype == 3 and not ctrl_line_had_op and ev["literal_verdict"] != "matches_oracle":
                        ev["tuned_verdict"] = "not_cisb"
                        ev["tuned_reason"] = "already_absent_in_control_build"
                    elif ev["benign_transforms_matched"]:
                        ev["tuned_verdict"] = "not_cisb"
                        ev["tuned_reason"] = "benign_equivalent_transform:" + ",".join(ev["benign_transforms_matched"])
                    elif ev["focus_line_retained"]:
                        ev["tuned_verdict"] = "not_cisb"
                        ev["tuned_reason"] = "operation_retained_at_entity_line_in_alternate_insn_form"
                    elif ctype == 3 and ctrl.get("literal_verdict") == "matches_oracle" and not ctrl_line_had_op:
                        ev["tuned_verdict"] = "not_cisb"
                        ev["tuned_reason"] = "already_absent_in_control_build"
                    else:
                        ev["tuned_verdict"] = "verified_cisb"
                        ev["tuned_reason"] = "target_operation_eliminated_without_equivalent_replacement"

                if ev.get("literal_verdict") == "matches_oracle":
                    any_literal_match = True
                if ev.get("tuned_verdict") == "verified_cisb":
                    any_verified_cisb = True
                opt_runs.append({{"opt": opt, **ev}})

            results.append({{
                "cc": cc,
                "family": fam,
                "compiler_version": ver_line,
                "in_documented_cisb_version_range": in_range,
                "documented_clauses": fam_cfg.get("version_clauses", []),
                "control": {{"opt": fam_cfg["control_opt"], "extra_flags": fam_cfg.get("control_extra_flags", []), **ctrl}},
                "trigger_runs": opt_runs,
            }})

    report = {{
        "case": CONFIG["case"],
        "oracle_id": CONFIG["oracle_id"],
        "target_function": CONFIG["target_function"],
        "poc": str(poc_path),
        "tuning_source": CONFIG["tuned_oracle"].get("tuning_source"),
        "adaptation_notes": CONFIG["tuned_oracle"].get("adaptation_notes"),
        "summary": {{
            "any_literal_oracle_match": any_literal_match,
            "any_verified_cisb": any_verified_cisb,
            "final_judgment": "cisb_verified" if any_verified_cisb else "not_triggered_under_tested_compilers",
        }},
        "compiler_results": results,
    }}
    args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")
    for cr in results:
        rng = "in-range" if cr["in_documented_cisb_version_range"] else "out-of-range"
        for tr in cr["trigger_runs"]:
            print(f"[{{cr['cc']}} ({{rng}}) {{tr['opt']}}] literal={{tr['literal_verdict']}} | tuned={{tr['tuned_verdict']}} ({{tr.get('tuned_reason', 'ok')}})")
    print("Final judgment:", report["summary"]["final_judgment"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def render_checker_script(base_profile, tuned_oracle, fn_name, std_flags):
    """Render standalone `checker.py` source code with embedded configuration."""
    config_obj = {
        "case": base_profile["case"],
        "oracle_id": base_profile["oracle_id"],
        "check_type_description": base_profile["check_type_description"],
        "target_function": fn_name,
        "poc_compile_flags": list(std_flags),
        "compilers": base_profile["compilers"],
        "tuned_oracle": tuned_oracle,
    }
    config_literal = pprint.pformat(config_obj, width=100, sort_dicts=False)
    return CHECKER_TEMPLATE.format(
        case=base_profile["case"],
        oracle_id=base_profile["oracle_id"],
        fn_name=fn_name,
        config_literal=config_literal,
    )


async def generate_and_run_checker_async(case, poc_path, fn_name, std_flags, entities_in_poc, out_dir, *,
                                         run_args=(), trace_dir=None, env_file=None,
                                         compilers=None, use_llm=True):
    """Read CISB oracle, tune to `poc_path`, write `checker.py`, and execute it to produce `check_result.json`."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    poc_path = Path(poc_path).resolve()

    base_profile, tuned = await tune_oracle_for_poc(
        case, poc_path, fn_name, std_flags, entities_in_poc,
        run_args=run_args, trace_dir=trace_dir, env_file=env_file, use_llm=use_llm,
    )
    (out_dir / "tuned_oracle.json").write_text(
        json.dumps({"base_oracle_id": base_profile["oracle_id"],
                    "reproduction_info": base_profile["reproduction_info"],
                    "compilers": base_profile["compilers"],
                    "tuned_oracle": tuned}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    checker_path = out_dir / "checker.py"
    script_code = render_checker_script(base_profile, tuned, fn_name, std_flags)
    checker_path.write_text(script_code, encoding="utf-8")
    checker_path.chmod(0o755)

    result_path = out_dir / "check_result.json"
    cmd = [sys.executable, str(checker_path), "--poc", str(poc_path), "--json-out", str(result_path)]
    if compilers:
        cmd.extend(["--cc", *compilers])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0 or not result_path.is_file():
        raise RuntimeError(f"Generated checker execution failed (rc={proc.returncode}): {proc.stderr or proc.stdout}")

    check_result = json.loads(result_path.read_bytes())
    return {
        "checker_script": str(checker_path),
        "tuned_oracle_file": str(out_dir / "tuned_oracle.json"),
        "check_result_file": str(result_path),
        "stdout": proc.stdout.strip(),
        "result": check_result,
    }


def generate_and_run_checker(case, poc_path, fn_name, std_flags, entities_in_poc, out_dir, **kwargs):
    return asyncio.run(generate_and_run_checker_async(case, poc_path, fn_name, std_flags, entities_in_poc, out_dir, **kwargs))
