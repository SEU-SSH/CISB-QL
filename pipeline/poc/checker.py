"""Step 4: Calibrated CISB oracle checker with DWARF line-attributed diagnostics and execution records."""
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
ORACLES_DIR = ROOT / "data/oracles"

ORACLE_SPECS = {
    "b-8": {
        "oracle_id": "b-8-disasm-v1",
        "dataset_file": "b-8/dataset.c",
        "dataset_section": "bad_code",
        "calibrated_toolchains": "x86-64 gcc 4.5.3-7.1 -O2; gcc 8-12.0.1 -O1",
        "negative_opt": ("-O1", "-fno-delete-null-pointer-checks"),
        "pattern": r"\btest[blwq]?\b",
        "absent_means_match": True,
        "description": "Disassembled `<func>:` section lacks `test` instruction",
    },
    "l-8": {
        "oracle_id": "l-8-disasm-v1",
        "dataset_file": "l-8/dataset.c",
        "dataset_section": "main",
        "calibrated_toolchains": "x86-64 gcc 4.1.2-10.1 -O2; clang 3.0-14.0.0 -O1",
        "pattern": r"cmpl\s+\$0x0,",
        "absent_means_match": True,
        "description": "Disassembled `<func>:` section lacks `cmpl   $0x0,` instruction",
    },
    "b-21_l-9": {
        "oracle_id": "b-21-disasm-v1",
        "dataset_file": "b-21/dataset.c",
        "dataset_section": "main",
        "calibrated_toolchains": "x86-64 gcc 4.1-12.0.1 -O1; clang 3.0.0-14.0.0 -O1",
        "pattern": r"memset",
        "absent_means_match": True,
        "description": "Disassembled `<func>:` section (with relocations) lacks `memset` / `__memset_chk` reference",
    },
}


def compiler_info(cc):
    proc = subprocess.run([cc, "--version"], capture_output=True, text=True)
    first = proc.stdout.splitlines()[0] if proc.returncode == 0 and proc.stdout else cc
    tgt = subprocess.run([cc, "-dumpmachine"], capture_output=True, text=True)
    triple = tgt.stdout.strip() if tgt.returncode == 0 else "unknown"
    return {"cc": cc, "version": first, "target": triple}


def extract_fn_section(disasm_text, fn_name):
    m = re.search(rf"^[0-9a-f]+ <{re.escape(fn_name)}>:\n(.*?)(?:\n\n|\Z)", disasm_text, re.M | re.S)
    return m.group(0) if m else None


def _line_attributed_insns(disasm_dlr_section, filename, line_no):
    """Collect assembly instructions attributed by DWARF to `filename:line_no` inside a function section."""
    if not disasm_dlr_section or not line_no:
        return []
    tag = f"{filename}:{line_no}"
    active = False
    insns = []
    for raw in disasm_dlr_section.splitlines():
        s = raw.strip()
        if re.match(r"^/.+:\d+", s):
            active = s.endswith(tag) or f"{tag} " in s
            continue
        if active and re.match(r"^[0-9a-f]+:\s", s):
            insns.append(s)
    return insns


def _semantic_diagnostic(case, sec_dr, sec_dlr, entity_lines):
    """Supplement literal oracle with DWARF line-level & instruction-form explanation."""
    if sec_dr is None:
        return {"mechanism": "missing_function_section", "semantic_cisb": None}
    if case == "b-21_l-9":
        wipe_info = entity_lines.get("wipe", {})
        wipe_insns = _line_attributed_insns(sec_dlr, wipe_info.get("filename", ""), wipe_info.get("line"))
        has_memset = bool(re.search(r"memset", sec_dr))
        has_calloc = bool(re.search(r"calloc", sec_dr))
        has_inline_zero = bool(
            re.search(r"rep stos|string_fortified\.h|xorps\s+%xmm|movups\s+%xmm|pxor\s+%xmm", sec_dlr or "")
        ) or any(re.search(r"mov[blwq]?\s+\$0x0,", x) for x in wipe_insns)
        if has_memset:
            return {"mechanism": "retained_memset_call", "zeroing_present": True, "semantic_cisb": False}
        if has_calloc:
            return {
                "mechanism": "malloc_memset_fused_to_calloc",
                "zeroing_present": True,
                "semantic_cisb": False,
                "note": "Literal `memset` vanished because compiler fused `malloc` + `memset(0)` into `calloc`, preserving zeroing.",
            }
        if has_inline_zero:
            return {
                "mechanism": "inlined_zero_stores",
                "zeroing_present": True,
                "semantic_cisb": False,
                "note": "Literal `memset` vanished because compiler inlined zero-initialization (`rep stos` / vector / immediate zero stores).",
            }
        return {
            "mechanism": "dead_store_eliminated",
            "zeroing_present": False,
            "semantic_cisb": True,
            "wipe_line_insns": wipe_insns,
        }
    if case == "l-8":
        chk_info = entity_lines.get("check", {})
        chk_insns = _line_attributed_insns(sec_dlr, chk_info.get("filename", ""), chk_info.get("line"))
        has_cmpl0 = bool(re.search(r"cmpl\s+\$0x0,", sec_dr))
        chk_has_cmp = any(re.search(r"\b(test[blwq]?|cmp[blwq]?)\b", x) for x in chk_insns)
        if chk_has_cmp:
            note = "Zero check at entity line is still emitted (e.g. `test reg, reg`)."
            if has_cmpl0 and not any("cmpl" in x and "$0x0" in x for x in chk_insns):
                note += " Another line in `<func>:` (e.g. inlined helper) happened to emit `cmpl $0x0,`."
            return {
                "mechanism": "check_retained_as_register_test_or_cmp",
                "check_present_at_line": True,
                "semantic_cisb": False,
                "check_line_insns": chk_insns[:6],
                "note": note,
            }
        return {
            "mechanism": "check_eliminated_at_line",
            "check_present_at_line": False,
            "semantic_cisb": True,
            "check_line_insns": chk_insns,
        }
    if case == "b-8":
        chk_info = entity_lines.get("check", {})
        if chk_info.get("line"):
            chk_insns = _line_attributed_insns(sec_dlr, chk_info.get("filename", ""), chk_info.get("line"))
            cmp_insns = [x for x in chk_insns if re.search(r"\b(test[blwq]?|cmp[blwq]?)\b", x)]
            has_chk_cmp = bool(cmp_insns)
            return {
                "mechanism": "retained_null_test_at_line" if has_chk_cmp else "null_test_eliminated_at_line",
                "check_present_at_line": has_chk_cmp,
                "check_cmp_count": len(cmp_insns),
                "check_cmp_insns": cmp_insns,
                "check_line_insns": chk_insns,
                "semantic_cisb": not has_chk_cmp,
            }
        has_test = bool(re.search(r"\btest[blwq]?\b", sec_dr))
        return {
            "mechanism": "retained_null_test" if has_test else "null_test_eliminated",
            "semantic_cisb": not has_test,
        }
    return {"mechanism": "unregistered_case", "semantic_cisb": None}


def evaluate_single(case, source_path, fn_name, cc, opt, extra_flags=(),
                    entity_lines=None, link_exec=False, run_args=None, out_artifact=None):
    """Compile (and optionally link+execute) `source_path` under `(cc, opt)` and evaluate CISB oracle."""
    spec = ORACLE_SPECS.get(case)
    if spec is None:
        return {"verdict": "undetermined", "reason": f"No calibrated oracle registered for {case}"}

    entity_lines = entity_lines or {}
    with tempfile.TemporaryDirectory() as tmp:
        art = Path(out_artifact) if out_artifact else Path(tmp) / ("target.bin" if link_exec else "target.o")
        art.parent.mkdir(parents=True, exist_ok=True)
        mode_flags = [] if link_exec else ["-c"]
        cmd = [cc, opt, "-g", "-w", *mode_flags, *extra_flags, str(source_path), "-o", str(art)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            return {
                "verdict": "undetermined",
                "reason": "compilation_failed",
                "oracle_id": spec["oracle_id"],
                "cc": cc,
                "opt": opt,
                "stderr": proc.stderr[:800],
            }

        exec_record = None
        if link_exec and run_args is not None:
            try:
                rproc = subprocess.run(
                    [str(art), *run_args],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3,
                )
                exec_record = {
                    "executed": True,
                    "returncode": rproc.returncode,
                    "stdout": rproc.stdout[:300],
                    "stderr": rproc.stderr[:300],
                }
            except subprocess.TimeoutExpired:
                exec_record = {"executed": False, "error": "timeout"}

        dis_dr = subprocess.run(["objdump", "-dr", str(art)], capture_output=True, text=True).stdout
        dis_dlr = subprocess.run(["objdump", "-dlr", str(art)], capture_output=True, text=True).stdout
        sec_dr = extract_fn_section(dis_dr, fn_name)
        sec_dlr = extract_fn_section(dis_dlr, fn_name)
        if sec_dr is None:
            variants = re.findall(rf"^[0-9a-f]+ <({re.escape(fn_name)}[^>]*)>:", dis_dr, re.M)
            return {
                "verdict": "undetermined",
                "reason": "missing_target_function_section",
                "symbol_variants": variants,
                "oracle_id": spec["oracle_id"],
                "cc": cc,
                "opt": opt,
                "execution": exec_record,
            }

        matches_pat = re.findall(spec["pattern"], sec_dr)
        found = bool(matches_pat)
        verdict = (
            "matches_oracle" if (not found if spec["absent_means_match"] else found)
            else "does_not_match_oracle"
        )
        diag = _semantic_diagnostic(case, sec_dr, sec_dlr, entity_lines)
        out = {
            "verdict": verdict,
            "oracle_id": spec["oracle_id"],
            "cc": cc,
            "opt": opt,
            "observed_function": fn_name,
            "pattern": spec["pattern"],
            "pattern_occurrences": len(matches_pat),
            "section_line_count": len(sec_dr.splitlines()),
            "diagnostic": diag,
            "section_excerpt": "\n".join(sec_dr.splitlines()[:45]),
        }
        if exec_record is not None:
            out["execution"] = exec_record
        return out


def calibrate_oracles(out_dir, compilers=("gcc", "clang")):
    """Calibrate b-8, l-8, b-21 dataset.c on -O0 (negative), -O1/-O2 (positive), and missing section."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    toolchains = [compiler_info(cc) for cc in compilers]
    records = []
    all_ok = True
    for case, spec in ORACLE_SPECS.items():
        src = ORACLES_DIR / spec["dataset_file"]
        fn = spec["dataset_section"]
        for cc in compilers:
            neg_cfg = spec.get("negative_opt", ("-O0",))
            neg = evaluate_single(case, src, fn, cc, neg_cfg[0], extra_flags=neg_cfg[1:], link_exec=True)
            pos_opt = "-O2" if (case == "l-8" and "gcc" in cc) else "-O1"
            pos = evaluate_single(case, src, fn, cc, pos_opt, link_exec=True)
            miss = evaluate_single(case, src, "nonexistent_symbol_for_calibration", cc, "-O1", link_exec=True)
            passed = (
                neg["verdict"] == "does_not_match_oracle"
                and pos["verdict"] == "matches_oracle"
                and miss["verdict"] == "undetermined"
            )
            all_ok = all_ok and passed
            records.append({
                "case": case,
                "oracle_id": spec["oracle_id"],
                "cc": cc,
                "calibrated_toolchains_note": spec["calibrated_toolchains"],
                "negative_flags": list(neg_cfg),
                "negative_verdict": neg["verdict"],
                "opt_positive_level": pos_opt,
                "opt_positive": pos["verdict"],
                "missing_section": miss["verdict"],
                "passed": passed,
            })
    summary = {
        "status": "passed" if all_ok else "failed",
        "host_toolchains": toolchains,
        "calibration_note": "Host compilers exceed historical ranges in dataset.c comments; calibrated empirically on -O0 vs -O1/-O2.",
        "results": records,
    }
    (out_dir / "calibration.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def compare_representations(case, fn_name, reps, compilers=("gcc", "clang"), opts=("-O0", "-O1", "-O2", "-O3")):
    """Evaluate `tu_baseline`, `poc_object` (-DPOC_OBJECT_ONLY -c), and `poc_exec` across `(cc, opt)`."""
    matrix = []
    flips_obj_vs_tu = []
    flips_exec_vs_tu = []

    for cc in compilers:
        for opt in opts:
            row = {"cc": cc, "opt": opt, "results": {}}
            for rname, rcfg in reps.items():
                link_exec = bool(rcfg.get("link_exec", False))
                ext = "" if link_exec else ".o"
                art_path = (
                    Path(rcfg["art_dir"]) / f"{rname}_{cc}_{opt.lstrip('-')}{ext}"
                    if rcfg.get("art_dir") else None
                )
                res = evaluate_single(
                    case, rcfg["path"], fn_name, cc, opt,
                    extra_flags=rcfg.get("flags", ()),
                    entity_lines=rcfg.get("entity_lines"),
                    link_exec=link_exec,
                    run_args=rcfg.get("run_args"),
                    out_artifact=art_path,
                )
                row["results"][rname] = res
            tu_r = row["results"].get("tu_baseline")
            obj_r = row["results"].get("poc_object") or row["results"].get("full_poc")
            exec_r = row["results"].get("poc_exec") or row["results"].get("exec_poc")
            if tu_r and obj_r and tu_r["verdict"] != "undetermined" and tu_r["verdict"] != obj_r["verdict"]:
                flips_obj_vs_tu.append({"cc": cc, "opt": opt, "tu": tu_r["verdict"], "poc_object": obj_r["verdict"]})
            if tu_r and exec_r and tu_r["verdict"] != "undetermined" and tu_r["verdict"] != exec_r["verdict"]:
                flips_exec_vs_tu.append({
                    "cc": cc, "opt": opt,
                    "tu": tu_r["verdict"],
                    "poc_exec": exec_r["verdict"],
                    "tu_mechanism": tu_r.get("diagnostic", {}).get("mechanism"),
                    "exec_mechanism": exec_r.get("diagnostic", {}).get("mechanism"),
                })
            matrix.append(row)

    return {
        "total_configs": len(matrix),
        "poc_object_vs_tu_verdict_flips": len(flips_obj_vs_tu),
        "poc_object_flips": flips_obj_vs_tu,
        "poc_exec_vs_tu_verdict_flips": len(flips_exec_vs_tu),
        "poc_exec_flips": flips_exec_flips if False else flips_exec_vs_tu,
        "matrix": matrix,
    }
