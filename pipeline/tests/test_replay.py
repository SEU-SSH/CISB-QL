"""Offline checks for the six retained queries and their frozen IR validators."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pipeline.cases_io import CASES, FINAL, load_ir, publish_query, replay
from pipeline.generation.protocol import CPP_ALL_VERSION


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
                        self.assertEqual((out / name).read_bytes(), (case_dir / "frozen/pack" / name).read_bytes())

    def test_case_dependencies_match_generation_library(self):
        self.assertIn(f"  codeql/cpp-all: {CPP_ALL_VERSION}\n", (FINAL / "qlpack.yml").read_text())
        for case_dir in sorted(CASES.iterdir()):
            with self.subTest(case=case_dir.name):
                pack = case_dir / "frozen/pack"
                manifest = (pack / "qlpack.yml").read_text()
                lock = (pack / "codeql-pack.lock.yml").read_text()
                self.assertIn(f"  codeql/cpp-all: {CPP_ALL_VERSION}\n", manifest)
                self.assertIn(f"  codeql/cpp-all:\n    version: {CPP_ALL_VERSION}\n", lock)
                self.assertEqual(lock, (FINAL / "codeql-pack.lock.yml").read_text())
                self.assertTrue((FINAL / f"{case_dir.name}.ql").is_file())

    def test_publish_replaces_only_its_case_after_lock_check(self):
        with TemporaryDirectory() as tmp:
            pack = Path(tmp) / "candidate"
            pack.mkdir()
            out = Path(tmp) / "final"
            out.mkdir()
            (out / "b-6.ql").write_text("earlier b-6")
            (out / "b-8.ql").write_text("earlier b-8")
            (out / "codeql-pack.lock.yml").write_text("shared lock")
            (pack / "query.ql").write_text("updated b-6")
            (pack / "codeql-pack.lock.yml").write_text("other lock")
            with patch("pipeline.cases_io.FINAL", out):
                with self.assertRaises(ValueError):
                    publish_query("b-6", pack)
                self.assertEqual((out / "b-6.ql").read_text(), "earlier b-6")
                (pack / "codeql-pack.lock.yml").write_text("shared lock")
                self.assertEqual(publish_query("b-6", pack), out / "b-6.ql")
            self.assertEqual((out / "b-6.ql").read_text(), "updated b-6")
            self.assertEqual((out / "b-8.ql").read_text(), "earlier b-8")

    def test_reverse_dominance_rejected(self):
        case_dir = CASES / "b-8"
        rows = json.loads((case_dir / "rows.json").read_bytes())
        rows[2]["slots"]["order"]["args"].reverse()
        with self.assertRaises(ValueError):
            load_ir(case_dir).render_query(rows)
