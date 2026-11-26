import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


CASES = Path(__file__).resolve().parent / "cases"
FINAL = CASES.with_name("final")


def publish_query(case_id, pack):
    """Publish a compiled query without exposing a partial .ql to folder runs."""
    target = FINAL / f"{case_id}.ql"
    if (pack / "codeql-pack.lock.yml").read_bytes() != (FINAL / "codeql-pack.lock.yml").read_bytes():
        raise ValueError("候选查询与正式查询目录的依赖锁不一致")
    with TemporaryDirectory(dir=FINAL) as tmp:
        staged = Path(tmp) / "query.tmp"
        shutil.copyfile(pack / "query.ql", staged)
        staged.replace(target)
    return target


def verify_frozen(case_dir):
    case_dir = Path(case_dir)
    frozen = (case_dir / "frozen").resolve()
    hashes = json.loads((case_dir / "freeze.json").read_text())["frozen_sha256"]
    for name, expected in hashes.items():
        path = (frozen / name).resolve()
        if not path.is_relative_to(frozen) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"冻结文件与记录不符：{name}")
    return frozen


def load_ir(case_dir):
    path = verify_frozen(case_dir) / "ir.py"
    spec = importlib.util.spec_from_file_location("frozen_ir", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replay(case_dir, output, rows_path=None):
    ir = load_ir(case_dir)
    query = ir.render_query(json.loads((rows_path or case_dir / "rows.json").read_bytes()))
    encoded = query.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    recorded = json.loads((case_dir / "history/replay.json").read_bytes())["query_sha256"]
    if rows_path is None and digest != recorded:
        raise ValueError("正式 IR 的重放结果与原始重放记录不符")
    output.mkdir(parents=True, exist_ok=False)
    for name in ("qlpack.yml", "codeql-pack.lock.yml"):
        shutil.copyfile(case_dir / "frozen/pack" / name, output / name)
    (output / "query.ql").write_bytes(encoded)
    return {"status": "passed", "query": str(output / "query.ql"), "sha256": digest,
            "matches_recorded_query": digest == recorded}
