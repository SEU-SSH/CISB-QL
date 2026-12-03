"""Step 1: Read CodeQL query hits and locate enclosing functions, TUs, macros and slice facts."""
import csv
import json
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .. import validation

QL_DIR = Path(__file__).resolve().parent / "ql"
CASE_ROLES = {
    "b-8": ("check", "deref"),
    "l-8": ("shift", "check"),
    "b-21_l-9": ("wipe", "obj"),
    "b-6": ("entity1", "entity2"),
    "l-2": ("entity1", "entity2"),
    "l-15": ("entity1", "entity2"),
}


def ensure_common_cache_env():
    """Auto-detect local CodeQL package cache if CODEQL_COMMON_CACHES is not already set."""
    if os.getenv("CODEQL_COMMON_CACHES"):
        return
    for cand in (
        validation.ROOT.parent / ".cache/codeql-common",
        Path.home() / ".codeql",
    ):
        if (cand / "packages").is_dir():
            os.environ["CODEQL_COMMON_CACHES"] = str(cand)
            return


def parse_db_metadata(db_dir):
    """Parse key metadata fields from codeql-database.yml."""
    meta = {"path": str(Path(db_dir).resolve())}
    yml = Path(db_dir) / "codeql-database.yml"
    if not yml.is_file():
        return meta
    for raw in yml.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line == "---" or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if v:
            meta[k] = v
    return meta


def load_hits(case, run_dir):
    """Read matched entity pairs from a pipeline `run` output directory."""
    run_dir = Path(run_dir)
    rows = json.loads((run_dir / "rows.json").read_bytes())["#select"]
    locs = json.loads((run_dir / "locations.json").read_bytes())["#select"]
    receipt = json.loads((run_dir / "receipt.json").read_bytes())
    roles = CASE_ROLES.get(case, ("entity1", "entity2"))
    hits = []
    for idx, (tuple_row, loc_row) in enumerate(zip(rows["tuples"], locs)):
        entities = {}
        for pos, role in enumerate(roles):
            loc = loc_row[pos]
            if loc is None:
                raise ValueError(f"Missing source location for {case} row {idx} role {role}")
            cell = tuple_row[pos]
            abs_path = unquote(urlsplit(loc["uri"]).path)
            entities[role] = {
                "label": cell.get("label", str(cell)) if isinstance(cell, dict) else str(cell),
                "path": abs_path,
                "filename": loc["filename"],
                "start_line": loc["start_line"],
                "start_column": loc["start_column"],
                "end_line": loc["end_line"],
                "end_column": loc["end_column"],
            }
        hits.append({
            "hit_id": f"{case}#{idx}",
            "case": case,
            "row_index": idx,
            "roles": list(roles),
            "query_sha256": receipt.get("query_sha256"),
            "entities": entities,
        })
    return hits


def query_context(db_dir, hits, work_dir):
    """Run context.ql once for all hits against `db_dir` and attach database facts per hit."""
    ensure_common_cache_env()
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    db_meta = parse_db_metadata(db_dir)
    if not hits:
        return {"database": db_meta, "hits": []}

    csv_path = work_dir / "targets.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        for h in hits:
            for role, ent in h["entities"].items():
                writer.writerow([
                    h["hit_id"], role, ent["path"],
                    ent["start_line"], ent["start_column"], ent["end_line"], ent["end_column"],
                ])

    bqrs = work_dir / "context.bqrs"
    decoded = work_dir / "context.json"
    cache = validation.ROOT.parent / ".cache/codeql-compile"
    cache.mkdir(parents=True, exist_ok=True)
    query_file = QL_DIR / "context.ql"

    for cmd in [
        ("query", "run", query_file, f"--database={Path(db_dir).resolve()}",
         f"--external=target={csv_path}", f"--output={bqrs}",
         "--threads=4", "--ram=4096", f"--compilation-cache={cache}"),
        ("bqrs", "decode", bqrs, "--format=json", f"--output={decoded}"),
    ]:
        res = validation._cli(*cmd, cwd=QL_DIR)
        if res["returncode"] != 0:
            raise RuntimeError(res["stderr"] or res["stdout"] or "context.ql failed")

    tables = {k: v["tuples"] for k, v in json.loads(decoded.read_bytes()).items()}
    compile_map = {}
    for tu, mode, args in tables.get("compileArgs", ()):
        compile_map.setdefault(tu, []).append({"mode": mode, "argv": args.splitlines()})

    inc_map = {}
    for tu, includer, text, included in tables.get("includeEdges", ()):
        inc_map.setdefault(tu, []).append({"includer": includer, "text": text, "included": included})

    enriched = []
    for h in hits:
        hid = h["hit_id"]
        trows = [r for r in tables.get("targets", ()) if r[0] == hid]
        if not trows:
            raise RuntimeError(f"Could not locate enclosing function in database for {hid}")
        for _, role, cls, *_ in trows:
            if role in h["entities"]:
                h["entities"][role]["ql_class"] = cls
        _, _, _, func, ffile, fstart, fend, linkage, inlined = trows[0]
        tus = sorted({r[1] for r in tables.get("units", ()) if r[0] == hid})
        macros = [
            {"name": r[1], "file": r[2], "line": r[3], "head": r[4], "body": r[5]}
            for r in tables.get("macros", ()) if r[0] == hid
        ]
        slice_rows = [
            {"role": r[1], "kind": r[2], "file": r[3], "line": r[4]}
            for r in tables.get("slice", ()) if r[0] == hid
        ]
        tu_records = [
            {
                "tu": tu,
                "compilations": compile_map.get(tu, []),
                "non_system_includes": sorted({
                    e["included"] for e in inc_map.get(tu, []) if not e["included"].startswith("/usr/")
                }),
            }
            for tu in tus
        ]
        enriched.append({
            **h,
            "database": db_meta,
            "target_function": {
                "name": func,
                "file": ffile,
                "start_line": fstart,
                "end_line": fend,
                "linkage": linkage,
                "inline": bool(inlined),
            },
            "translation_units": tu_records,
            "invoked_macros": macros,
            "slice_facts": slice_rows,
        })
    return {"database": db_meta, "hits": enriched}
