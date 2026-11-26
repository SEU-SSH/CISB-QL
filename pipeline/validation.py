"""Run CodeQL queries and compare their first two entities with the frozen cases."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit, unquote
import zipfile


ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "regression"
DATABASES = ROOT.parent / "databases/regression"


def _save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _cli(*args, cwd=None):
    executable = os.getenv("CODEQL_PATH") or shutil.which("codeql") or "/usr/local/codeql/codeql"
    argv = [executable, *map(str, args)]
    if os.getenv("CODEQL_COMMON_CACHES") and args and args[0] in ("query", "database", "pack"):
        argv.append(f"--common-caches={os.environ['CODEQL_COMMON_CACHES']}")
    start = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=300)
        result = dict(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        result = dict(returncode=None, stdout="", stderr=str(exc))
    return dict(argv=argv, seconds=time.monotonic() - start, **result)


def _query_file(query):
    path = Path(query).resolve()
    return path / "query.ql" if path.is_dir() else path


async def compile_query(query_dir):
    query = _query_file(query_dir)
    result = _cli("query", "compile", "--check-only", "--threads=1", "--format=json", query,
                  cwd=query.parent)
    status = "passed" if result["returncode"] == 0 else "infrastructure_error"
    if result["returncode"] == 2:
        try:
            messages = [m for r in json.loads(result["stdout"]) for m in r["messages"]
                        if m["severity"] == "ERROR"]
            if messages and all((query.parent / m["position"]["fileName"]).resolve() == query
                                for m in messages):
                status = "query_error"
        except (KeyError, TypeError, ValueError):
            pass
    return dict(status=status, **result)


def _new_output(path):
    folder = Path(path).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError(f"Output directory must be empty: {folder}")
    return folder


def _location(entity):
    if not isinstance(entity, dict) or not isinstance(entity.get("url"), dict):
        return None
    loc = entity["url"]
    uri = loc.get("uri")
    if not isinstance(uri, str) or urlsplit(uri).scheme != "file":
        return None
    coords = [loc.get(field) for field in ("startLine", "startColumn", "endLine", "endColumn")]
    if not all(type(n) is int and n >= 1 for n in coords) or coords[2:] < coords[:2]:
        return None
    return {"uri": uri, "filename": Path(unquote(urlsplit(uri).path)).name,
            "start_line": coords[0], "start_column": coords[1],
            "end_line": coords[2], "end_column": coords[3]}


def run_query(query, database, output_dir):
    """Save raw BQRS, decoded JSON and per-column source locations in a fresh directory."""
    output = _new_output(output_dir)
    query = _query_file(query)
    db = Path(database).resolve()
    bqrs, decoded = output / "result.bqrs", output / "rows.json"
    cache = ROOT.parent / ".cache/codeql-compile"
    cache.mkdir(parents=True, exist_ok=True)
    receipt = {"status": "failed", "database": str(db), "query": str(query), "commands": []}
    try:
        receipt["query_sha256"] = hashlib.sha256(query.read_bytes()).hexdigest()
        for command in [
            ("query", "run", query, f"--database={db}", f"--output={bqrs}",
             "--threads=1", "--ram=2048", f"--compilation-cache={cache}"),
            ("bqrs", "decode", bqrs, "--format=json", "--entities=all", f"--output={decoded}"),
        ]:
            result = _cli(*command, cwd=query.parent)
            receipt["commands"].append(result)
            if result["returncode"] != 0:
                raise ValueError(result["stderr"] or result["stdout"] or "CodeQL command failed")
        tables = json.loads(decoded.read_bytes())
        locations = {name: [[_location(cell) for cell in row] for row in table["tuples"]]
                     for name, table in tables.items()}
        _save(output / "locations.json", locations)
        receipt.update(status="executed", row_counts={k: len(v) for k, v in locations.items()})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        receipt["error"] = str(exc)
    _save(output / "receipt.json", receipt)
    return receipt


def _check_archive(db, sample):
    with zipfile.ZipFile(db / "src.zip") as archive:
        names = [n for n in archive.namelist() if Path(n).name == sample["filename"]]
        if len(names) != 1 or hashlib.sha256(archive.read(names[0])).hexdigest() != sample["source_sha256"]:
            raise ValueError(f"Regression database source mismatch: {db}")


def _database(case_dir, sample, db_root):
    filename, identifier = sample["filename"], sample["id"]
    if Path(identifier).name != identifier or filename != identifier + ".c":
        raise ValueError("Sample identifiers must match their C source filenames")
    source = case_dir / filename
    if hashlib.sha256(source.read_bytes()).hexdigest() != sample["source_sha256"]:
        raise ValueError(f"Regression source mismatch: {source}")
    db = db_root / case_dir.name / identifier
    if not db.exists():
        db.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=db.parent) as temp:
            stage = Path(temp) / "database"
            build = shlex.join(["gcc", "-O0", "-c", str(source), "-o", str(Path(temp) / "sample.o")])
            created = _cli("database", "create", stage, "--language=cpp",
                           f"--source-root={case_dir}", f"--command={build}", "--threads=1")
            if created["returncode"] != 0:
                raise ValueError(f"Database creation failed for {identifier}: {created['stderr']}")
            _check_archive(stage, sample)
            try:
                stage.rename(db)
            except OSError:
                if not db.is_dir():
                    raise
    _check_archive(db, sample)
    return db


def _starts(pair, filename):
    return tuple((loc.get("filename", filename), loc["start_line"], loc["start_column"])
                 for loc in pair)


def regress(case, query, output_dir, databases_root=None):
    """Run every labeled case. Rebuild missing databases from the bundled C source."""
    case_dir = FIXTURES / case
    if case_dir.parent != FIXTURES:
        raise ValueError(f"Unknown regression case: {case}")
    samples = json.loads((case_dir / "samples.json").read_bytes())
    if not samples or len({s["id"] for s in samples}) != len(samples):
        raise ValueError("Expected a nonempty suite with unique sample IDs")
    output = _new_output(output_dir)
    db_root = Path(databases_root or DATABASES).resolve()
    results = []
    for s in samples:
        item = {"id": s["id"], "status": "failed", "expected_pairs": s["expected_pairs"]}
        try:
            if type(s["expected_match"]) is not bool or s["expected_match"] != bool(s["expected_pairs"]):
                raise ValueError(f"Invalid expected_pairs for {s['id']}")
            db = _database(case_dir, s, db_root)
            dest = output / s["id"]
            receipt = run_query(query, db, dest)
            if receipt["status"] != "executed":
                raise ValueError(receipt["error"])
            item["query_sha256"] = receipt["query_sha256"]
            table = json.loads((dest / "rows.json").read_bytes())["#select"]
            if [c["kind"] for c in table["columns"][:2]] != ["Entity", "Entity"]:
                raise ValueError("Expected source entities in the first two columns")
            pairs = [row[:2] for row in json.loads((dest / "locations.json").read_bytes())["#select"]]
            if any(len(p) != 2 or any(x is None for x in p) for p in pairs):
                raise ValueError("Missing source locations in result pair")
            item["observed_pairs"] = pairs
            observed = sorted(_starts(p, s["filename"]) for p in pairs)
            expected = sorted(_starts(p, s["filename"]) for p in s["expected_pairs"])
            item["status"] = "passed" if observed == expected else "mismatch"
        except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile) as exc:
            item["error"] = str(exc)
        results.append(item)
    passed = sum(r["status"] == "passed" for r in results)
    summary = {"case": case, "status": "passed" if passed == len(samples) else "failed",
               "passed": passed, "total": len(samples), "samples": results}
    _save(output / "suite.json", summary)
    return summary
