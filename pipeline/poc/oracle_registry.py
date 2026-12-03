"""Load base CISB verification specifications (compilers, flags, oracle check modes) from data/."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
CONFIGS_PATH = ROOT / "data/oracle-configs.json"
ORACLES_DIR = ROOT / "data/oracles"

VERSION_CLAUSE_RE = re.compile(
    r"(?:(arm64|arm|avr|x86[-_]64|x86)\s+)?"
    r"(?:(?:gcc|clang|llvm)\s*)?"
    r"(\d+(?:\.\d+)*)"
    r"(?:\s*-\s*(\d+(?:\.\d+)*|trunk))?"
    r"\s*([^\n;]*)",
    re.I,
)


def parse_version_clauses(spec_str, default_arch="x86-64"):
    """Parse strings like '4.5.3-7.1 -O2; 8-16.0.1 -O1' into structured version+flag clauses."""
    if not spec_str or not spec_str.strip():
        return []
    clauses = []
    for raw_part in spec_str.split(";"):
        part = raw_part.strip()
        if not part:
            continue
        m = VERSION_CLAUSE_RE.match(part)
        if not m:
            continue
        arch = (m.group(1) or default_arch).lower().replace("_", "-")
        vmin = m.group(2)
        vmax = m.group(3) or vmin
        rest = (m.group(4) or "").strip()
        opt_m = re.search(r"-(O[0-3s])\b", rest)
        min_opt = "-" + opt_m.group(1) if opt_m else "-O2"
        extra = [tok for tok in rest.split() if tok != min_opt and tok.startswith("-")]
        clauses.append({
            "arch": arch,
            "min_version": vmin,
            "max_version": vmax,
            "trigger_opt": min_opt,
            "extra_flags": extra,
            "raw": part,
        })
    return clauses


def _comment_version_fallback(comment_text, family):
    """Extract version clauses from dataset.c header comments when CSV leaves a compiler column blank."""
    if not comment_text:
        return []
    clauses = []
    pat = r"\bgcc\b" if family == "gcc" else r"\bclang\b"
    for line in comment_text.splitlines():
        clean = line.strip().lstrip("*").strip()
        if re.search(pat, clean, re.I):
            sub = re.sub(r"^(?:x86[-_]64\s+)?(?:gcc|clang)\s*", "", clean, flags=re.I)
            clauses.extend(parse_version_clauses(sub))
    return clauses


def _opt_ladder_from(min_opt):
    order = ["-O0", "-O1", "-O2", "-O3"]
    if min_opt not in order:
        return [min_opt]
    idx = order.index(min_opt)
    return order[max(1, idx):] if idx >= 1 else ["-O0"]


def load_cisb_oracle(case_or_id):
    """Return the complete base CISB verification profile for `case_or_id`."""
    reg = json.loads(CONFIGS_PATH.read_bytes())
    oid = reg["case_to_oracle"].get(case_or_id, case_or_id)
    if oid not in reg["oracles"]:
        raise KeyError(f"No CISB oracle entry found for `{case_or_id}` (resolved id `{oid}`)")

    entry = reg["oracles"][oid]
    repro = entry.get("reproduction_info", {})
    comment = entry.get("dataset_comment", "")
    ds_path = ORACLES_DIR / oid / "dataset.c"
    ds_code = ds_path.read_text(encoding="utf-8", errors="replace") if ds_path.is_file() else ""

    gcc_clauses = [
        c for c in (parse_version_clauses(repro.get("gcc_versions", "")) or _comment_version_fallback(comment, "gcc"))
        if c["arch"] in ("x86-64", "x86")
    ]
    clang_clauses = [
        c for c in (parse_version_clauses(repro.get("llvm_versions", "")) or _comment_version_fallback(comment, "clang"))
        if c["arch"] in ("x86-64", "x86")
    ]

    by_family = {}
    for cfg in entry["configs"]:
        fam = cfg["compiler_family"]
        by_family.setdefault(fam, {})[cfg["opt"]] = cfg

    # Pick representative trigger config (prefer -O2 or -O1)
    sample_cfgs = entry["configs"]
    primary_cfg = next((c for c in sample_cfgs if c["opt"] in ("-O2", "-O1")), sample_cfgs[0])
    check_type = primary_cfg["check_type"]

    compilers = {}
    for fam, clauses in (("gcc", gcc_clauses), ("clang", clang_clauses)):
        fam_cfgs = by_family.get(fam, {})
        if not fam_cfgs and not clauses:
            continue
        ref_cc = next((c["reference_cc"] for c in fam_cfgs.values() if c.get("reference_cc")), fam)
        # Candidate binaries: prefer documented reference binary (e.g. gcc-12, clang-14) then generic host binary
        prefs = []
        for c in clauses:
            maj = c["max_version"].split(".")[0]
            if maj.isdigit() and int(maj) <= 18:
                cand = f"{fam}-{maj}"
                if cand not in prefs:
                    prefs.append(cand)
        if ref_cc not in prefs:
            prefs.append(ref_cc)
        if fam not in prefs:
            prefs.append(fam)

        min_opts = [c["trigger_opt"] for c in clauses]
        trig_opts = sorted(
            {o for mo in min_opts for o in _opt_ladder_from(mo)},
            key=lambda x: ("-O0", "-O1", "-O2", "-O3").index(x) if x in ("-O0", "-O1", "-O2", "-O3") else 99,
        ) or [o for o in ("-O1", "-O2", "-O3") if o in fam_cfgs] or ["-O2"]

        extra_flags = []
        for c in clauses:
            for fl in c["extra_flags"]:
                if fl not in extra_flags:
                    extra_flags.append(fl)
        for c in fam_cfgs.values():
            if c.get("default_option"):
                for fl in c["default_option"].split():
                    if fl not in extra_flags:
                        extra_flags.append(fl)

        o0_cfg = fam_cfgs.get("-O0")
        o2_cfg = fam_cfgs.get("-O2") or fam_cfgs.get("-O1") or primary_cfg
        # Detect if O0 uses a different instruction form (like b-8: 'cmp' at -O0 vs 'test' at -O1+)
        control_opt = "-O0"
        control_extra = []
        if oid == "b-8":
            control_opt = "-O1"
            control_extra = ["-fno-delete-null-pointer-checks"]

        compilers[fam] = {
            "family": fam,
            "preferred_binaries": prefs,
            "version_clauses": clauses,
            "control_opt": control_opt,
            "control_extra_flags": control_extra,
            "control_test_str": o0_cfg["test_str"] if o0_cfg else o2_cfg["test_str"],
            "trigger_opts": trig_opts,
            "trigger_test_str": o2_cfg["test_str"],
            "extra_flags": extra_flags,
        }

    return {
        "case": case_or_id,
        "oracle_id": oid,
        "special_cause": entry.get("special_cause", ""),
        "check_type": check_type,
        "check_type_description": reg["check_type_descriptions"][str(check_type)],
        "orig_section_name": primary_cfg["section_name"],
        "orig_test_str": primary_cfg["test_str"],
        "orig_input": primary_cfg["input"],
        "default_option": primary_cfg["default_option"],
        "reproduction_info": repro,
        "dataset_comment": comment,
        "dataset_path": str(ds_path) if ds_path.is_file() else None,
        "dataset_source": ds_code,
        "compilers": compilers,
    }
