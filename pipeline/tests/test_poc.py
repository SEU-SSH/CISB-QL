"""Offline unit tests for PoC extraction, provider configuration, and CISB oracle calibration."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pipeline.poc import checker, checker_gen, extractor, oracle_registry, synthesizer


class PocWorkflowUnitTest(unittest.TestCase):
    def test_oracle_calibration_passes_on_host_compilers(self):
        with TemporaryDirectory() as tmp:
            res = checker.calibrate_oracles(Path(tmp))
            self.assertEqual(res["status"], "passed")
            self.assertEqual(len(res["results"]), 6)
            for item in res["results"]:
                self.assertTrue(item["passed"], msg=str(item))

    def test_poc_provider_loading_supports_ds_and_fallback_prefixes(self):
        with TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "DS_MODEL_NAME=deepseek-flash\n"
                "DS_API_KEY=secret-primary-key\n"
                "DS_API_URL=https://primary.example.com/v1\n"
                "FALLBACK_API_KEY=secret-fallback-key\n"
                "FALLBACK_API_URL=https://fallback.example.com/v1\n",
                encoding="utf-8",
            )
            plan = synthesizer.load_poc_providers(env_path, environ={})
            pub = plan.public()
            self.assertEqual([p["name"] for p in pub["profiles"]], ["primary", "fallback"])
            self.assertIn("secret-primary-key", plan.sensitive)
            self.assertIn("secret-fallback-key", plan.sensitive)

    def test_extract_standalone_and_assemble_executable_poc(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            inc = root / "include"
            inc.mkdir()
            (inc / "types.h").write_text(
                "#ifndef TYPES_H\n#define TYPES_H\n"
                "#define ITEM_BYTES 32\n"
                "typedef struct item_s { char buf[ITEM_BYTES]; int tag; } item_t;\n"
                "int ext_process(item_t *it);\n"
                "#endif\n",
                encoding="utf-8",
            )
            tu = root / "worker.c"
            tu.write_text(
                '#include <stdlib.h>\n#include <string.h>\n#include "types.h"\n'
                "int unrelated_fn(int x) { return x + 1; }\n"
                "static int target_worker(int flag) {\n"
                "    item_t *p = (item_t *)malloc(sizeof(item_t));\n"
                "    if (!p) return -1;\n"
                "    memset(p, 0, sizeof(*p));\n"
                "    if (flag && ext_process(p) == 0) { free(p); return 0; }\n"
                "    free(p);\n"
                "    return 1;\n"
                "}\n",
                encoding="utf-8",
            )
            poc = extractor.extract_standalone_poc(tu, [f"-I{inc}"], "target_worker")
            self.assertNotIn("unrelated_fn", poc["code"])
            self.assertEqual([f["name"] for f in poc["external_functions"]], ["ext_process"])

            full_file = root / "full_poc.c"
            full_file.write_text(poc["code"], encoding="utf-8")
            eval_o0 = checker.evaluate_single("b-21_l-9", full_file, "target_worker", "gcc", "-O0")
            self.assertEqual(eval_o0["verdict"], "does_not_match_oracle")

            spec = {
                "extra_includes": [],
                "extra_declarations": "",
                "stubs_code": "POC_NOIPA int ext_process(item_t *it) { volatile long s = poc_opaque_state; (void)s; return it->tag; }",
                "main_code": "int main(void) { return target_worker(1) < 0 ? 1 : 0; }",
                "run_args": [],
                "expected_exit_codes": [0],
                "notes": "smoke test",
            }
            unified_code = synthesizer.assemble_unified_poc(poc, spec)
            poc_file = root / "poc.c"
            poc_file.write_text(unified_code, encoding="utf-8")

            # 1) Isolated object mode (-DPOC_OBJECT_ONLY -c): -O0 retains memset, -O2 fuses malloc+memset to calloc
            eval_o0 = checker.evaluate_single(
                "b-21_l-9", poc_file, "target_worker", "gcc", "-O0", extra_flags=("-DPOC_OBJECT_ONLY",)
            )
            self.assertEqual(eval_o0["verdict"], "does_not_match_oracle")
            eval_o2 = checker.evaluate_single(
                "b-21_l-9", poc_file, "target_worker", "gcc", "-O2", extra_flags=("-DPOC_OBJECT_ONLY",)
            )
            self.assertEqual(eval_o2["diagnostic"]["mechanism"], "malloc_memset_fused_to_calloc")
            self.assertFalse(eval_o2["diagnostic"]["semantic_cisb"])

            # 2) Standalone executable mode (default)
            ver = synthesizer.verify_compile_and_execute(poc_file, [], [], [0])
            self.assertTrue(ver["passed"], msg=str(ver))

            # 3) Generated standalone checker.py distinguishes non-CISB (calloc fusion) vs true CISB (DSE)
            gen_neg = checker_gen.generate_and_run_checker(
                "b-21_l-9", poc_file, "target_worker", [],
                {"wipe": {"filename": "poc.c", "line": 31}, "obj": {"filename": "poc.c", "line": 29}},
                root / "chk_neg", use_llm=False,
            )
            self.assertEqual(gen_neg["result"]["summary"]["final_judgment"], "not_triggered_under_tested_compilers")

            dse_poc = root / "dse_poc.c"
            dse_poc.write_text(
                "#include <stdlib.h>\n#include <string.h>\n"
                "__attribute__((noinline, used)) int dead_wipe(int n) {\n"
                "    char *buf = (char *)malloc(32);\n"
                "    if (!buf) return -1;\n"
                "    buf[0] = (char)n;\n"
                "    memset(buf, 0, 32);\n"
                "    free(buf);\n"
                "    return 0;\n"
                "}\n"
                "#ifndef POC_OBJECT_ONLY\nint main(void) { return dead_wipe(7); }\n#endif\n",
                encoding="utf-8",
            )
            gen_pos = checker_gen.generate_and_run_checker(
                "b-21_l-9", dse_poc, "dead_wipe", [],
                {"wipe": {"filename": "dse_poc.c", "line": 7}, "obj": {"filename": "dse_poc.c", "line": 4}},
                root / "chk_pos", use_llm=False,
            )
            self.assertEqual(gen_pos["result"]["summary"]["final_judgment"], "cisb_verified")

    def test_oracle_registry_loads_all_six_cases(self):
        for case in ("b-8", "l-8", "b-21_l-9", "b-6", "l-2", "l-15"):
            prof = oracle_registry.load_cisb_oracle(case)
            self.assertIn(prof["check_type"], range(1, 8))
            self.assertTrue(prof["compilers"], msg=f"No compilers parsed for {case}")


if __name__ == "__main__":
    unittest.main()
