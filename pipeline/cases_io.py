import hashlib
import importlib.util
import json
from pathlib import Path
import shutil


CASES = Path(__file__).resolve().parent / "cases"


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
    reference = (case_dir / "final/query.ql").read_bytes()
    if rows_path is None and encoded != reference:
        raise ValueError("正式 IR 的重放结果与保存的 QL 不符")
    output.mkdir(parents=True, exist_ok=False)
    for name in ("qlpack.yml", "codeql-pack.lock.yml"):
        shutil.copyfile(case_dir / "frozen/pack" / name, output / name)
    (output / "query.ql").write_bytes(encoded)
    return {"status": "passed", "query": str(output / "query.ql"), "sha256": hashlib.sha256(encoded).hexdigest(),
            "matches_recorded_query": encoded == reference}
