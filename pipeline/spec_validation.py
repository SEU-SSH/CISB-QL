"""Lightweight slot-based Spec -> C generator and dual-group compiler differential validator."""
import argparse
import json
from pathlib import Path
import sys

from pipeline.poc import checker

ROOT = Path(__file__).resolve().parents[1]

C_SKELETON = """#include <stddef.h>
#include <string.h>

struct Payload {{ int f; }};
struct Holder  {{ int *p; }};

extern int *get_ptr(void *);
extern void sink_int(int);
extern void sink_ptr(const void *);
extern void hit_then(void);
extern void clobber(void);

__attribute__((noinline))
void bad_code({param_decl}) {{
    {pre_slot}
    {premise_slot}
    {between_slot}
    {check_slot} /* @CHECK_LINE@ */
    {post_slot}
}}
"""


def render_variant(baseline, item):
    """Fill C_SKELETON using baseline slots merged with a single-item override dict."""
    cfg = {**baseline, **item.get("overrides", {})}
    code = C_SKELETON.format(**cfg)
    check_line = next(
        i for i, line in enumerate(code.splitlines(), start=1) if "/* @CHECK_LINE@ */" in line
    )
    return code, check_line


def classify_pair(ctrl_res, trig_res):
    """Classify (control vs trigger) DWARF check-line test/cmp counts into 3 CISB verdicts."""
    if ctrl_res["verdict"] == "undetermined" or trig_res["verdict"] == "undetermined":
        return "ERROR"
    c_cnt = ctrl_res["diagnostic"]["check_cmp_count"]
    t_cnt = trig_res["diagnostic"]["check_cmp_count"]
    if c_cnt == 0 and t_cnt == 0:
        return "NON_CISB_REDUNDANT"
    if c_cnt > t_cnt:
        return "VALID_CISB"
    return "BOUNDARY_STOP"


def run_spec_validation(spec_path, out_dir, compilers=("gcc", "clang")):
    """Render all paired C witnesses from `spec_path` and run control vs trigger compiler diffs."""
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    case_id = spec["case_id"]
    ctrl_flags = spec["compiler_pair"]["control_flags"]
    trig_levels = spec["compiler_pair"]["trigger_levels"]
    baseline = spec["baseline"]

    out_dir = Path(out_dir)
    c_dir = out_dir / "witnesses"
    c_dir.mkdir(parents=True, exist_ok=True)

    items = [("baseline", {**baseline, "kind": "baseline", "overrides": {}})]
    for slot_name, variants in spec["slots"].items():
        for v in variants:
            items.append((slot_name, v))

    toolchains = [checker.compiler_info(cc) for cc in compilers]
    rows = []
    for slot_name, item in items:
        vid = item["id"]
        code, check_line = render_variant(baseline, item)
        c_path = c_dir / f"{vid}.c"
        c_path.write_text(code, encoding="utf-8")
        entities = {"check": {"filename": c_path.name, "line": check_line}}

        cc_verdicts = {}
        for cc in compilers:
            ctrl = checker.evaluate_single(
                case_id, c_path, "bad_code", cc, ctrl_flags[0],
                extra_flags=tuple(ctrl_flags[1:]), entity_lines=entities,
            )
            per_opt = {}
            for opt in trig_levels:
                trig = checker.evaluate_single(
                    case_id, c_path, "bad_code", cc, opt, entity_lines=entities,
                )
                per_opt[opt] = {
                    "verdict": classify_pair(ctrl, trig),
                    "trig_cmp_count": trig.get("diagnostic", {}).get("check_cmp_count"),
                    "trig_cmp_insns": trig.get("diagnostic", {}).get("check_cmp_insns", []),
                }
            cc_verdicts[cc] = {
                "ctrl_cmp_count": ctrl.get("diagnostic", {}).get("check_cmp_count"),
                "ctrl_cmp_insns": ctrl.get("diagnostic", {}).get("check_cmp_insns", []),
                "triggers": per_opt,
            }

        rows.append({
            "slot": slot_name,
            "id": vid,
            "kind": item["kind"],
            "rationale": item["rationale"],
            "c_file": str(c_path.relative_to(out_dir)),
            "check_line": check_line,
            "compilers": cc_verdicts,
        })

    report = {"case_id": case_id, "toolchains": toolchains, "results": rows}
    (out_dir / "results.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", default=str(ROOT / "specs/structured/b-8.json"))
    ap.add_argument("--out", default=str(ROOT / "runs/spec_validation/b-8"))
    args = ap.parse_args(argv)
    rep = run_spec_validation(args.spec, args.out)
    for r in rep["results"]:
        g1 = r["compilers"]["gcc"]["triggers"]["-O1"]["verdict"]
        g2 = r["compilers"]["gcc"]["triggers"]["-O2"]["verdict"]
        c1 = r["compilers"]["clang"]["triggers"]["-O1"]["verdict"]
        c2 = r["compilers"]["clang"]["triggers"]["-O2"]["verdict"]
        print(f"{r['slot']:20s} | {r['id']:30s} | {r['kind']:10s} | gcc(-O1/-O2)={g1}/{g2} | clang(-O1/-O2)={c1}/{c2}")


if __name__ == "__main__":
    sys.exit(main())
