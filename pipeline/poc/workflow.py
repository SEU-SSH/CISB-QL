"""End-to-end PoC construction and oracle verification workflow for a CodeQL case + database."""
import asyncio
import json
from pathlib import Path

from .. import validation
from ..cases_io import FINAL
from . import checker, checker_gen, extractor, locator, synthesizer


def _save(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _locate_line_in_code(code_lines, orig_fn_lines, orig_fn_start, target_orig_line, target_fn_name):
    """Map an original 1-based line inside `target_fn` to its 1-based line in a generated PoC file."""
    offset = target_orig_line - orig_fn_start
    if offset < 0 or offset >= len(orig_fn_lines):
        return None
    needle = orig_fn_lines[offset].strip()
    if not needle:
        return None
    in_fn = False
    for idx, line in enumerate(code_lines, 1):
        if target_fn_name in line and "(" in line and not line.strip().endswith(";"):
            in_fn = True
        if in_fn and line.strip() == needle:
            return idx
    return None


async def run_poc_workflow_async(case, database, out_dir, *, run_dir=None, query=None,
                                 compilers=("gcc", "clang"), build_exec=True, env_file=None):
    """Execute Steps 1-4 for all hits of `case` on `database` and write structured artifacts."""
    locator.ensure_common_cache_env()
    out_dir = validation._new_output(out_dir)
    db_dir = Path(database).resolve()

    if run_dir is None:
        run_dir = out_dir / "query_run"
        qfile = (Path(query) if query else FINAL / f"{case}.ql").resolve()
        receipt = validation.run_query(qfile, db_dir, run_dir)
        if receipt["status"] != "executed":
            raise RuntimeError(f"Query execution failed: {receipt.get('error')}")
    else:
        run_dir = Path(run_dir).resolve()

    raw_hits = locator.load_hits(case, run_dir)
    ctx = locator.query_context(db_dir, raw_hits, out_dir / "context")
    src_root = extractor.unpack_sources(db_dir, out_dir / "src_tree")
    toolchains = [checker.compiler_info(cc) for cc in compilers]

    hit_reports = []
    all_passed = True
    fn_cache = {}
    site_cache = {}

    for idx, hit in enumerate(ctx["hits"]):
        fn_name = hit["target_function"]["name"]
        fn_key = (hit["target_function"]["file"], fn_name)
        hdir = out_dir / f"hit_{idx:02d}_{fn_name}"
        hdir.mkdir(parents=True, exist_ok=True)
        art_dir = hdir / "artifacts"

        # Step 3 structured slice annotations (exported as review evidence without mutating target function)
        _save(hdir / "slice_evidence.json", {
            "hit_id": hit["hit_id"],
            "target_function": hit["target_function"],
            "entities": hit["entities"],
            "slice_facts": hit["slice_facts"],
        })

        poc_path = hdir / "poc.c"
        if fn_key in fn_cache:
            cached = fn_cache[fn_key]
            tu_build = cached["tu_build"]
            extracted = cached["extracted"]
            std_flags = cached["std_flags"]
            poc_path.write_text(cached["poc_code"], encoding="utf-8")
            synth_summary = cached["synth_summary"] and {
                **cached["synth_summary"], "poc": str(poc_path), "reused_from": cached["origin_hit"],
            }
        else:
            # Step 2a: Static TU recovery + dependency closure extraction
            tu_build = extractor.resolve_tu_build(hit, src_root, cc=compilers[0])
            extracted = extractor.extract_standalone_poc(
                tu_build["tu_local"], tu_build["flags"], fn_name,
                invoked_macros=hit["invoked_macros"],
                keep_small_static=True,
            )
            std_flags = [f for f in tu_build["flags"] if f.startswith("-std=")]

            # Step 2b: Produce unified single-file `poc.c`
            synth_summary = None
            if build_exec:
                synth_summary = await synthesizer.synthesize_executable_poc(
                    hit, extracted, std_flags, hdir / "trace",
                    poc_dest=poc_path, env_file=env_file, compilers=compilers,
                )
                if synth_summary["status"] != "passed":
                    all_passed = False
                    poc_path.write_text(synthesizer.assemble_unified_poc(extracted), encoding="utf-8")
            else:
                poc_path.write_text(synthesizer.assemble_unified_poc(extracted), encoding="utf-8")

            fn_cache[fn_key] = {
                "origin_hit": hit["hit_id"],
                "tu_build": tu_build,
                "extracted": extracted,
                "std_flags": std_flags,
                "poc_code": poc_path.read_text(encoding="utf-8"),
                "synth_summary": synth_summary,
            }

        orig_fn_lines = extracted["target_unit"]["orig_text"].splitlines()
        orig_fn_start = extracted["target_unit"]["orig_start_line"]
        poc_lines = poc_path.read_text(encoding="utf-8").splitlines()

        tu_ent_lines, poc_ent_lines = {}, {}
        for role, ent in hit["entities"].items():
            tu_ent_lines[role] = {"filename": ent["filename"], "line": ent["start_line"]}
            pl = _locate_line_in_code(poc_lines, orig_fn_lines, orig_fn_start, ent["start_line"], fn_name)
            poc_ent_lines[role] = {"filename": poc_path.name, "line": pl}

        reps = {
            "tu_baseline": {
                "path": tu_build["tu_local"],
                "flags": tu_build["flags"],
                "entity_lines": tu_ent_lines,
                "link_exec": False,
                "art_dir": art_dir,
            },
            "poc_object": {
                "path": poc_path,
                "flags": ["-DPOC_OBJECT_ONLY", *std_flags],
                "entity_lines": poc_ent_lines,
                "link_exec": False,
                "art_dir": art_dir,
            },
        }
        if synth_summary and synth_summary["status"] == "passed":
            reps["poc_exec"] = {
                "path": poc_path,
                "flags": std_flags,
                "entity_lines": poc_ent_lines,
                "link_exec": True,
                "run_args": synth_summary["run_args"],
                "art_dir": art_dir,
            }

        # Step 4a: Generate PoC-tailored `checker.py` from base CISB oracle and execute it
        primary_role = hit["roles"][0]
        site_key = (*fn_key, hit["entities"][primary_role]["start_line"])
        run_args = synth_summary["run_args"] if (synth_summary and synth_summary["status"] == "passed") else []
        if site_key in site_cache:
            prev = site_cache[site_key]
            for fname in ("checker.py", "tuned_oracle.json", "check_result.json"):
                (hdir / fname).write_bytes((prev["dir"] / fname).read_bytes())
            (hdir / "checker.py").chmod(0o755)
            generated_checker = {
                **prev["gen"],
                "checker_script": str(hdir / "checker.py"),
                "tuned_oracle_file": str(hdir / "tuned_oracle.json"),
                "check_result_file": str(hdir / "check_result.json"),
            }
            comparison = prev["comparison"]
        else:
            generated_checker = await checker_gen.generate_and_run_checker_async(
                case, poc_path, fn_name, std_flags, poc_ent_lines, hdir,
                run_args=run_args, trace_dir=hdir / "trace", env_file=env_file,
                compilers=compilers, use_llm=build_exec,
            )
            comparison = checker.compare_representations(case, fn_name, reps, compilers=compilers)
            site_cache[site_key] = {"dir": hdir, "gen": generated_checker, "comparison": comparison}
        tu_o2 = [m["results"]["tu_baseline"] for m in comparison["matrix"] if m["opt"] == "-O2"]

        report = {
            "hit_id": hit["hit_id"],
            "case": case,
            "database_sha": hit["database"].get("sha"),
            "target_function": hit["target_function"],
            "entities": hit["entities"],
            "build_config": {
                "tu": tu_build["tu_orig"],
                "config_source": tu_build["config_source"],
                "flags_count": len(tu_build["flags"]),
            },
            "poc_artifacts": {
                "tu_lines": Path(tu_build["tu_local"]).read_bytes().count(b"\n"),
                "poc": str(poc_path),
                "poc_lines": len(poc_lines),
                "checker_script": generated_checker["checker_script"],
                "tuned_oracle": generated_checker["tuned_oracle_file"],
                "check_result": generated_checker["check_result_file"],
                "kept_macros": extracted["kept_macros"],
                "kept_declarations": extracted["kept_declarations"],
                "external_functions": [f["name"] for f in extracted["external_functions"]],
                "slice_evidence": str(hdir / "slice_evidence.json"),
                "executable_synthesis": synth_summary,
            },
            "checker_execution": generated_checker["result"]["summary"],
            "o2_tu_summary": [
                {
                    "cc": r["cc"],
                    "literal_verdict": r["verdict"],
                    "mechanism": r.get("diagnostic", {}).get("mechanism"),
                    "semantic_cisb": r.get("diagnostic", {}).get("semantic_cisb"),
                }
                for r in tu_o2
            ],
            "fidelity": {
                "total_configs": comparison["total_configs"],
                "poc_object_vs_tu_verdict_flips": comparison["poc_object_vs_tu_verdict_flips"],
                "poc_exec_vs_tu_verdict_flips": comparison["poc_exec_vs_tu_verdict_flips"],
                "poc_exec_flips": comparison["poc_exec_flips"],
            },
            "comparison": comparison,
        }
        _save(hdir / "report.json", report)
        hit_reports.append({k: v for k, v in report.items() if k != "comparison"})

    summary = {
        "status": "passed" if all_passed else "partial",
        "case": case,
        "database": ctx["database"],
        "toolchains": toolchains,
        "hit_count": len(hit_reports),
        "hits": hit_reports,
    }
    _save(out_dir / "summary.json", summary)
    return summary


def run_poc_workflow(case, database, out_dir, **kwargs):
    return asyncio.run(run_poc_workflow_async(case, database, out_dir, **kwargs))


async def _gen_checkers_for_batch_async(batch_dir, *, compilers=None, use_llm=True, env_file=None):
    """Generate and execute `checker.py` for every `hit_*` directory inside an existing PoC batch."""
    batch_dir = Path(batch_dir).resolve()
    hit_dirs = sorted(batch_dir.glob("hit_*")) if (batch_dir / "summary.json").is_file() else [batch_dir]
    outputs = []
    for hdir in hit_dirs:
        rep = json.loads((hdir / "report.json").read_bytes())
        poc_path = Path(rep["poc_artifacts"]["poc"])
        poc_lines = poc_path.read_text(encoding="utf-8").splitlines()
        fn_name = rep["target_function"]["name"]

        # Locate exact entity line numbers inside poc.c
        ent_in_poc = {}
        m_cmp = rep.get("comparison", {}).get("matrix", [])
        # Extract std_flags from existing report/artifacts if present
        std_flags = []
        if "gnu99" in poc_path.read_text(encoding="utf-8")[:500] or rep["case"] and "libpcap" in str(batch_dir):
            std_flags = ["-std=gnu99"]
        src_root = batch_dir / "src_tree"
        orig_file = src_root / rep["target_function"]["file"].lstrip("/")
        if orig_file.is_file():
            all_orig = orig_file.read_text(encoding="utf-8", errors="replace").splitlines()
            fs = rep["target_function"]["start_line"]
            fe = rep["target_function"]["end_line"]
            orig_fn_lines = all_orig[fs - 1:fe]
            for role, ent in rep["entities"].items():
                pl = _locate_line_in_code(poc_lines, orig_fn_lines, fs, ent["start_line"], fn_name)
                ent_in_poc[role] = {"filename": poc_path.name, "line": pl}
        else:
            for role, ent in rep["entities"].items():
                ent_in_poc[role] = {"filename": poc_path.name, "line": ent["start_line"]}

        synth = rep["poc_artifacts"].get("executable_synthesis") or {}
        run_args = synth.get("run_args", [])
        gen = await checker_gen.generate_and_run_checker_async(
            rep["case"], poc_path, fn_name, std_flags, ent_in_poc, hdir,
            run_args=run_args, trace_dir=hdir / "trace", env_file=env_file,
            compilers=compilers, use_llm=use_llm,
        )
        rep["poc_artifacts"]["checker_script"] = gen["checker_script"]
        rep["poc_artifacts"]["tuned_oracle"] = gen["tuned_oracle_file"]
        rep["poc_artifacts"]["check_result"] = gen["check_result_file"]
        rep["checker_execution"] = gen["result"]["summary"]
        _save(hdir / "report.json", rep)
        outputs.append({
            "hit_id": rep["hit_id"],
            "target_function": fn_name,
            "checker_script": gen["checker_script"],
            "check_result": gen["check_result_file"],
            "stdout": gen["stdout"],
            "summary": gen["result"]["summary"],
        })

    if (batch_dir / "summary.json").is_file():
        summ = json.loads((batch_dir / "summary.json").read_bytes())
        by_id = {o["hit_id"]: o for o in outputs}
        for h in summ.get("hits", ()):
            if h["hit_id"] in by_id:
                o = by_id[h["hit_id"]]
                h["poc_artifacts"]["checker_script"] = o["checker_script"]
                h["poc_artifacts"]["check_result"] = o["check_result"]
                h["checker_execution"] = o["summary"]
        _save(batch_dir / "summary.json", summ)
    return {"status": "passed", "checked_hits": len(outputs), "hits": outputs}


def generate_checkers_for_batch(batch_dir, **kwargs):
    return asyncio.run(_gen_checkers_for_batch_async(batch_dir, **kwargs))
