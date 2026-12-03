"""Step 2b: LLM-assisted executable PoC synthesis using .env DS_* and FALLBACK_* credentials."""
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from openai import AsyncOpenAI

from ..generation.protocol import BackendError, json_object, redact, response_text
from ..generation.providers import FailoverBackend, Profile, ProviderPlan, ResponsesBackend

PROJECT = Path(__file__).resolve().parents[2]

POC_ATTR_HEADER = """\
#if defined(__GNUC__) && !defined(__clang__)
#define POC_NOIPA __attribute__((noipa, noinline, used))
#else
#define POC_NOIPA __attribute__((noinline, used))
#endif
static volatile long poc_opaque_state = 0;
"""

SYSTEM_PROMPT = """\
You construct minimal, self-contained C driver and stub code around a verbatim real-world target function so that the resulting single-file PoC compiles, links, and executes cleanly without crashing.

Strict rules:
1. Return ONLY a single JSON object (no markdown fences, no prose outside JSON) with exact keys:
   - "extra_includes": array of standard C `#include <...>` strings needed by your stubs or `main` (e.g. `["#include <stdio.h>", "#include <stdint.h>"]`), or `[]`.
   - "extra_declarations": string of any missing C forward/type declarations if needed, or `""`.
   - "stubs_code": C definitions for EVERY function listed in `external_functions`. Each stub MUST:
     * match the exact return type and parameter types of its `prototype` (do NOT use `static`, because non-static prototypes already appear in `preamble_code`),
     * be prefixed with `POC_NOIPA` so the compiler treats calls from the target function as opaque external calls (never inlined or constant-folded into the target function). Note: `POC_NOIPA` and `static volatile long poc_opaque_state = 0;` are ALREADY defined by the assembler header — do NOT redefine `POC_NOIPA` or `poc_opaque_state`!
     * read `poc_opaque_state` (e.g. `volatile long s = poc_opaque_state; (void)s;`) and return realistic values so execution reaches the matched `entities` without infinite loops or invalid memory accesses (e.g., if a function controls a `for (;;)` retry loop, return 0 on the first call and 1 on the second call so both the retry/free path and loop termination execute!).
     * Do NOT define standard libc functions (`malloc`, `free`, `memset`, `fprintf`, `snprintf`, `exit`, `setjmp`, etc.) and do NOT redefine the target function or functions already defined in `preamble_code`.
   - "main_code": a complete `int main(int argc, char **argv)` definition that allocates/initializes valid arguments (structs, buffers, lengths) and calls the target function so execution reaches the matched entities cleanly, freeing any returned heap pointer if non-NULL, and returning `0`.
   - "run_args": array of command-line argument strings to pass when running `./exec_poc` (usually `[]`).
   - "expected_exit_codes": array of acceptable non-crash exit codes (usually `[0]`, or `[0, 1]` if the target function legitimately calls `exit(1)` on malformed input after executing the matched entities).
   - "notes": one-sentence summary of how `main` and the stubs reach the matched entities.
"""


def load_poc_providers(env_file=None, default_model="deepseek-chat", environ=None):
    """Load DS_* primary and FALLBACK_DS_* / FALLBACK_* fallback profiles from .env."""
    env_file = Path(env_file or PROJECT / ".env")
    values = dotenv_values(env_file) if env_file.is_file() else {}
    environ = os.environ if environ is None else environ

    def setting(name, default=None):
        val = values[name] if name in values else environ.get(name)
        return val.strip() if isinstance(val, str) and val.strip() else default

    common_model = setting("DS_MODEL_NAME", default_model)
    profiles, rejected, sensitive = [], [], []
    candidates = (
        ("primary", "DS", common_model),
        ("fallback_ds", "FALLBACK_DS", setting("FALLBACK_DS_MODEL_NAME", setting("FALLBACK_MODEL_NAME", common_model))),
        ("fallback", "FALLBACK", setting("FALLBACK_MODEL_NAME", common_model)),
    )
    seen_pairs = set()
    for label, prefix, model in candidates:
        key_name, url_name = prefix + "_API_KEY", prefix + "_API_URL"
        from_file = key_name in values or url_name in values
        source = values if from_file else environ
        key = (source.get(key_name) or "").strip()
        url = (source.get(url_name) or "").strip()
        sensitive.extend(v for v in (key, url) if v)
        if not key or not url:
            rejected.append({"profile": label, "reason": f"missing {key_name}/{url_name}"})
            continue
        if (key, url) in seen_pairs:
            continue
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            rejected.append({"profile": label, "reason": "invalid API URL"})
            continue
        seen_pairs.add((key, url))
        profiles.append(Profile(label, model, key, url,
                                (".env:" if from_file else "environment:") + key_name + "/" + url_name))

    if not profiles:
        raise ValueError("Configure DS_API_KEY/DS_API_URL or FALLBACK_[DS_]API_KEY/FALLBACK_[DS_]API_URL in .env")
    plan = ProviderPlan(profiles, tuple(sensitive))
    plan.events.append({"event": "configured", "selected": profiles[0].name, "unavailable": rejected})
    return plan


async def _chat_completions_fallback(profile, instructions, user_content, cfg, trace):
    """Fallback for OpenAI-compatible endpoints (e.g. api.deepseek.com) that only expose /chat/completions."""
    models_to_try = [profile.model]
    if "deepseek.com" in (urlsplit(profile.api_url).hostname or "") and profile.model == "deepseek-flash":
        models_to_try.append("deepseek-chat")

    async with AsyncOpenAI(api_key=profile.api_key, base_url=profile.api_url,
                           max_retries=1, timeout=cfg["timeout_seconds"]) as client:
        last_err = None
        for model_name in models_to_try:
            started = time.monotonic()
            event = {"mode": "chat_completions", "model": model_name, "provider": profile.public()}
            trace.append(event)
            try:
                resp = await client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": user_content},
                    ],
                    temperature=cfg["temperature"],
                    max_tokens=min(cfg["max_output_tokens"], 8192),
                )
                dumped = resp.model_dump(mode="json", exclude_none=True)
                event["response"] = dumped
                text = (dumped.get("choices") or [{}])[0].get("message", {}).get("content", "")
                if not text or not text.strip():
                    raise BackendError("empty chat.completions content")
                return text
            except Exception as exc:
                last_err = exc
                event["error"] = {"type": type(exc).__name__, "message": str(exc)}
            finally:
                event["seconds"] = time.monotonic() - started
        raise BackendError(f"chat_completions_failed: {last_err}") from last_err


async def request_json(plan, cfg, instructions, payload, trace):
    """Query configured DS / FALLBACK providers, supporting both Responses API and Chat Completions."""
    user_text = json.dumps(payload, ensure_ascii=False)
    inputs = [{"role": "user", "content": user_text}]
    while plan.active < len(plan.profiles):
        idx = plan.active
        profile = plan.profiles[idx]
        start = len(trace)
        try:
            async with ResponsesBackend({**cfg, "model": profile.model}, profile.api_key, profile.api_url) as backend:
                raw_resp = await backend.generate(instructions, inputs, trace)
                for ev in trace[start:]:
                    ev["provider"] = profile.public()
                return response_text(raw_resp)
        except Exception as err_resp:
            for ev in trace[start:]:
                ev["provider"] = profile.public()
            # Try chat.completions on the same profile if Responses endpoint is unsupported (e.g. 404 on api.deepseek.com)
            try:
                return await _chat_completions_fallback(profile, instructions, user_text, cfg, trace)
            except Exception as err_chat:
                if idx + 1 >= len(plan.profiles):
                    raise RuntimeError(
                        redact(f"All providers failed: responses={err_resp}; chat={err_chat}", plan.sensitive)
                    ) from err_chat
                plan.active = idx + 1
                plan.events.append({
                    "event": "api_failover",
                    "from": profile.name,
                    "to": plan.profiles[plan.active].name,
                    "at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                    "reason": redact(f"{err_resp} | {err_chat}", plan.sensitive),
                })
    raise RuntimeError("No active provider profile")


def _strip_code_fences(text):
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _validate_spec(obj, ext_fns):
    required = ("extra_includes", "extra_declarations", "stubs_code", "main_code",
                "run_args", "expected_exit_codes", "notes")
    for k in required:
        if k not in obj:
            raise ValueError(f"Missing required JSON field: {k}")
    if not isinstance(obj["extra_includes"], list) or not all(isinstance(x, str) for x in obj["extra_includes"]):
        raise ValueError("extra_includes must be a list of strings")
    if not isinstance(obj["extra_declarations"], str) or not isinstance(obj["stubs_code"], str):
        raise ValueError("extra_declarations and stubs_code must be strings")
    if not isinstance(obj["main_code"], str) or "main" not in obj["main_code"]:
        raise ValueError("main_code must define int main(...)")
    if not isinstance(obj["run_args"], list) or not all(isinstance(x, str) for x in obj["run_args"]):
        raise ValueError("run_args must be a list of strings")
    if (not isinstance(obj["expected_exit_codes"], list) or not obj["expected_exit_codes"]
            or not all(isinstance(x, int) and 0 <= x < 128 for x in obj["expected_exit_codes"])):
        raise ValueError("expected_exit_codes must be a non-empty list of ints in 0..127")
    for fn in ext_fns:
        if not re.search(rf"\b{re.escape(fn['name'])}\b", obj["stubs_code"]):
            raise ValueError(f"stubs_code is missing definition for external function `{fn['name']}`")


def assemble_unified_poc(extracted, model_spec=None):
    """Build a single unified `poc.c` supporting both standalone execution and `-DPOC_OBJECT_ONLY -c`."""
    blocks = [
        "/* Auto-constructed standalone PoC:\n"
        " *   Executable build: cc -O2 poc.c -o poc && ./poc\n"
        " *   Isolated object check: cc -O2 -DPOC_OBJECT_ONLY -c poc.c -o poc.o\n"
        " */",
    ]
    if model_spec is not None:
        extra_inc = "\n".join(x.strip() for x in model_spec["extra_includes"] if x.strip())
        if extra_inc:
            blocks.append(f"#ifndef POC_OBJECT_ONLY\n{extra_inc}\n#endif")

    blocks.append(extracted["preamble_code"].strip())

    if model_spec is None:
        attr = "__attribute__((used)) " if extracted["target_unit"]["is_static"] else ""
        blocks.append("/* --- Verbatim target function from repository --- */\n"
                      + attr + extracted["target_unit"]["orig_text"].strip())
        return "\n\n".join(blocks) + "\n"

    guard_top = [
        "#ifdef POC_OBJECT_ONLY",
        "#define POC_TARGET_ATTR __attribute__((used))" if extracted["target_unit"]["is_static"] else "#define POC_TARGET_ATTR",
        "#else",
        POC_ATTR_HEADER.strip(),
        "#define POC_TARGET_ATTR POC_NOIPA",
    ]
    if model_spec["extra_declarations"].strip():
        guard_top.append(model_spec["extra_declarations"].strip())
    if model_spec["stubs_code"].strip():
        guard_top.append("/* --- LLM-synthesized opaque stubs for external symbols --- */\n"
                         + model_spec["stubs_code"].strip())
    guard_top.append("#endif /* !POC_OBJECT_ONLY */")
    blocks.append("\n\n".join(guard_top))

    blocks.append("/* --- Verbatim target function from repository --- */\nPOC_TARGET_ATTR "
                  + extracted["target_unit"]["orig_text"].strip())
    blocks.append("#ifndef POC_OBJECT_ONLY\n/* --- LLM-synthesized execution driver --- */\n"
                  + model_spec["main_code"].strip() + "\n#endif /* !POC_OBJECT_ONLY */")
    return "\n\n".join(blocks) + "\n"


# Keep backward-compatible alias
assemble_exec_poc = assemble_unified_poc


def verify_compile_and_execute(source_path, std_flags, run_args, expected_exit_codes, compilers=("gcc", "clang")):
    """Compile, link, and execute `source_path` across compilers at -O0 and -O2."""
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for cc in compilers:
            for opt in ("-O0", "-O2"):
                exe = tdir / f"poc_{cc}_{opt.lstrip('-')}"
                cproc = subprocess.run(
                    [cc, opt, "-g", *std_flags, str(source_path), "-o", str(exe)],
                    capture_output=True, text=True, timeout=30,
                )
                if cproc.returncode != 0:
                    return {
                        "passed": False,
                        "stage": "compile_or_link",
                        "cc": cc,
                        "opt": opt,
                        "stderr": cproc.stderr[:1500],
                        "runs": runs,
                    }
                try:
                    rproc = subprocess.run(
                        [str(exe), *run_args],
                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3,
                    )
                except subprocess.TimeoutExpired:
                    return {
                        "passed": False,
                        "stage": "runtime_timeout",
                        "cc": cc,
                        "opt": opt,
                        "stderr": "Execution timed out after 3s (likely infinite loop in stub or driver)",
                        "runs": runs,
                    }
                rec = {
                    "cc": cc,
                    "opt": opt,
                    "returncode": rproc.returncode,
                    "stdout": rproc.stdout[:500],
                    "stderr": rproc.stderr[:500],
                }
                runs.append(rec)
                if rproc.returncode < 0 or rproc.returncode >= 128 or rproc.returncode not in expected_exit_codes:
                    return {
                        "passed": False,
                        "stage": "runtime_exit",
                        "cc": cc,
                        "opt": opt,
                        "returncode": rproc.returncode,
                        "stderr": f"Unexpected exit code {rproc.returncode} (expected {expected_exit_codes}). stderr={rproc.stderr[:500]}",
                        "runs": runs,
                    }
    return {"passed": True, "runs": runs}


async def synthesize_executable_poc(hit, extracted, std_flags, out_dir, *,
                                    poc_dest=None, env_file=None, compilers=("gcc", "clang"), max_repairs=3):
    """Use .env DS_* / FALLBACK_* models with compile+run verification to produce unified `poc.c`."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = load_poc_providers(env_file)
    cfg = {"temperature": 0.2, "max_output_tokens": 32768, "timeout_seconds": 180}

    case_dir = PROJECT / "pipeline/cases" / hit["case"] / "frozen"
    spec_text = (case_dir / "spec.md").read_text(encoding="utf-8") if (case_dir / "spec.md").is_file() else ""

    trace = []
    attempts = []
    feedback = None
    exec_path = Path(poc_dest) if poc_dest else (out_dir / "poc.c")

    try:
        for attempt_idx in range(max_repairs + 1):
            payload = {
                "case": hit["case"],
                "spec": spec_text,
                "target_function": hit["target_function"],
                "entities": hit["entities"],
                "slice_facts": hit.get("slice_facts", []),
                "preamble_code": extracted["preamble_code"],
                "external_functions": extracted["external_functions"],
                "verbatim_target_function": extracted["target_unit"]["orig_text"],
                "feedback": feedback,
            }
            raw_text = await request_json(plan, cfg, SYSTEM_PROMPT, payload, trace)
            rec = {"attempt": attempt_idx + 1, "raw_output": raw_text}
            attempts.append(rec)
            try:
                spec_obj = json_object(_strip_code_fences(raw_text))
                _validate_spec(spec_obj, extracted["external_functions"])
            except (ValueError, TypeError) as verr:
                rec["status"] = "invalid_json_or_schema"
                rec["error"] = str(verr)
                feedback = {"previous_output": raw_text[:2000], "validation_error": str(verr)}
                continue

            candidate_code = assemble_unified_poc(extracted, spec_obj)
            cand_file = out_dir / f"candidate_{attempt_idx + 1}.c"
            cand_file.write_text(candidate_code, encoding="utf-8")
            # Verify isolated object build (-DPOC_OBJECT_ONLY -c) AND full executable build+run
            obj_chk = subprocess.run(
                [compilers[0], "-O2", "-DPOC_OBJECT_ONLY", "-c", *std_flags, str(cand_file),
                 "-o", str(out_dir / "obj_check.o")],
                capture_output=True, text=True, timeout=30,
            )
            (out_dir / "obj_check.o").unlink(missing_ok=True)
            if obj_chk.returncode != 0:
                ver = {"passed": False, "stage": "object_only_compile", "cc": compilers[0],
                       "opt": "-O2", "stderr": obj_chk.stderr[:1500], "runs": []}
            else:
                ver = verify_compile_and_execute(
                    cand_file, std_flags, spec_obj["run_args"], spec_obj["expected_exit_codes"], compilers=compilers
                )
            rec["verification"] = ver
            if ver["passed"]:
                rec["status"] = "passed"
                exec_path.write_text(candidate_code, encoding="utf-8")
                summary = redact({
                    "status": "passed",
                    "attempts": len(attempts),
                    "repairs": attempt_idx,
                    "providers": plan.public(),
                    "provider_events": plan.events,
                    "poc": str(exec_path),
                    "poc_lines": candidate_code.count("\n"),
                    "run_args": spec_obj["run_args"],
                    "expected_exit_codes": spec_obj["expected_exit_codes"],
                    "notes": spec_obj["notes"],
                    "execution_runs": ver["runs"],
                }, plan.sensitive)
                (out_dir / "synthesis.json").write_text(
                    json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
                (out_dir / "model_trace.json").write_text(
                    json.dumps(redact({"attempts": attempts, "trace": trace}, plan.sensitive),
                               indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
                return summary

            rec["status"] = ver["stage"]
            feedback = {
                "previous_spec": spec_obj,
                "failure_stage": ver["stage"],
                "compiler": ver.get("cc"),
                "opt": ver.get("opt"),
                "diagnostic": ver.get("stderr"),
            }

        summary = redact({
            "status": "failed",
            "attempts": len(attempts),
            "repairs": max_repairs,
            "providers": plan.public(),
            "provider_events": plan.events,
            "last_feedback": feedback,
        }, plan.sensitive)
        (out_dir / "synthesis.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "model_trace.json").write_text(
            json.dumps(redact({"attempts": attempts, "trace": trace}, plan.sensitive),
                       indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return summary
    except Exception as exc:
        (out_dir / "model_trace.json").write_text(
            json.dumps(redact({"attempts": attempts, "trace": trace, "fatal": str(exc)}, plan.sensitive),
                       indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        raise
