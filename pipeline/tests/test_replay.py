"""Offline checks for the six retained queries and their frozen IR validators."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pipeline.cases_io import CASES, load_ir, replay


class FrozenQueriesTest(unittest.TestCase):
    def test_recorded_queries_replay(self):
        with TemporaryDirectory() as tmp:
            for case_dir in sorted(CASES.iterdir()):
                with self.subTest(case=case_dir.name):
                    out = Path(tmp) / case_dir.name
                    result = replay(case_dir, out)
                    historical = json.loads((case_dir / "history/replay.json").read_bytes())
                    self.assertEqual(result["sha256"], historical["query_sha256"])
                    self.assertEqual(hashlib.sha256((case_dir / "rows.json").read_bytes()).hexdigest(),
                                     historical["ir_sha256"])
                    for name in ("qlpack.yml", "codeql-pack.lock.yml"):
                        self.assertEqual((out / name).read_bytes(), (case_dir / "final" / name).read_bytes())

    def test_reverse_dominance_rejected(self):
        case_dir = CASES / "b-8"
        rows = json.loads((case_dir / "rows.json").read_bytes())
        rows[2]["slots"]["order"]["args"].reverse()
        with self.assertRaises(ValueError):
            load_ir(case_dir).render_query(rows)
