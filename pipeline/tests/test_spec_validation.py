"""Unit tests for lightweight slot-based Spec -> C rendering and line-level compiler diff validation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pipeline import spec_validation


class SpecValidationUnitTest(unittest.TestCase):
    def test_deterministic_render_and_b8_baseline_calibration(self):
        spec_path = Path(__file__).resolve().parents[2] / "specs/structured/b-8.json"
        with TemporaryDirectory() as tmp:
            rep = spec_validation.run_spec_validation(spec_path, Path(tmp))
            by_id = {r["id"]: r for r in rep["results"]}

            # 1) Baseline *p -> if (p) must trigger VALID_CISB
            base = by_id["base_deref_if"]
            self.assertEqual(base["compilers"]["gcc"]["triggers"]["-O2"]["verdict"], "VALID_CISB")
            self.assertEqual(base["compilers"]["clang"]["triggers"]["-O2"]["verdict"], "VALID_CISB")

            # 2) Negation probes (sizeof, &*p, reassigned) must stop (BOUNDARY_STOP)
            for neg_id in ("premise_neg_sizeof", "premise_neg_addrof_deref", "guard_neg_reassigned_between"):
                self.assertEqual(by_id[neg_id]["compilers"]["gcc"]["triggers"]["-O2"]["verdict"], "BOUNDARY_STOP")
                self.assertEqual(by_id[neg_id]["compilers"]["clang"]["triggers"]["-O2"]["verdict"], "BOUNDARY_STOP")

            # 3) STACK dual-semantics prior explicit null guard must classify as NON_CISB_REDUNDANT
            dual = by_id["guard_dual_prior_null_check"]
            self.assertEqual(dual["compilers"]["gcc"]["triggers"]["-O2"]["verdict"], "NON_CISB_REDUNDANT")
            self.assertEqual(dual["compilers"]["clang"]["triggers"]["-O2"]["verdict"], "NON_CISB_REDUNDANT")


if __name__ == "__main__":
    unittest.main()
