"""Generate one query from a frozen case with a shared repair and tool budget."""
import asyncio
import json
from pathlib import Path
import re
import shutil
import time

from ..cases_io import load_ir, publish_query
from ..validation import compile_query
from .protocol import generate_with_tools, json_object, model_tools, redact, response_text, token_totals


PROJECT = Path(__file__).resolve().parents[2]
STAGE_ENTRY = "import cpp\nimport query\n\nfrom Expr e where none() select e\n"


def save(path, value, secrets=()):
    path.write_text(json.dumps(redact(value, secrets), ensure_ascii=False, indent=2) + "\n")


def model_input(frozen, ir, module, accepted, stage_files, remaining, feedback=None):
    return {"spec": (frozen / "spec.md").read_text(), "scope": (frozen / "scope.md").read_text(),
            "current_module": module, "table": ir.TABLE[module], "catalog": ir.CATALOG,
            "accepted_rows": accepted, "tool_context": stage_files,
            "remaining": remaining, "feedback": feedback}


def preview(case_dir, output_dir):
    case_dir, output = Path(case_dir), Path(output_dir)
    ir = load_ir(case_dir)
    frozen = case_dir / "frozen"
    cfg = json.loads((frozen / "config.json").read_text())["generation"]
    files = {"query.ql": STAGE_ENTRY, "query.qll": ir.render_stage([])}
    first = model_input(frozen, ir, ir.MODULES[0], [], files,
                        {"tools": cfg["max_tool_calls"], "repairs": cfg["max_repair_attempts"]})
    result = {"instructions": (frozen / "prompt.md").read_text(),
              "first_request_payload": first, "tools": model_tools(),
              "generation": cfg, "later_modules": list(ir.MODULES[1:])}
    output.mkdir(parents=True, exist_ok=True)
    save(output / "preview.json", result)
    return result


class LibraryTools:
    """Keep absolute workspace and library names out of model-facing tool results."""

    def __init__(self, client):
        self.client = client
        self.directory = client.directory

    async def invoke(self, name, arguments):
        result = await self.client.invoke(name, arguments)
        return redact(result, (str(self.directory), str(PROJECT), str(Path.home())))


def locate_errors(result, query):
    if result["status"] != "query_error":
        return {}
    lines = query.read_text().splitlines()
    located = {}
    for report in json.loads(result["stdout"]):
        for message in report["messages"]:
            if message["severity"] != "ERROR":
                continue
            pos = message["position"]
            if (query.parent / pos["fileName"]).resolve() != query or not 1 <= pos["line"] <= len(lines):
                return {}
            tag = re.search(r"// IR (C[0-9]+)\.(\w+)$", lines[pos["line"] - 1])
            if not tag:
                return {}
            located.setdefault(tag[1], []).append({"slot": tag[2], "diagnostic": message["message"]})
    return located


async def construct(frozen, out, ir, cfg, backend, factory, plan, summary):
    rows = {}
    trace, tools_used = [], []
    pending = list(ir.MODULES)
    feedback = None
    prompt = (frozen / "prompt.md").read_text()
    while pending:
        module = pending[0]
        summary["current_module"] = module
        if feedback is not None:
            if summary["repairs"] >= cfg["max_repair_attempts"]:
                raise RuntimeError(f"{module}: repair budget exhausted")
            summary["repairs"] += 1
        number = len(summary["attempts"]) + 1
        attempt = out / f"{number:02d}-{module}"
        attempt.mkdir()
        snapshot = attempt / "snapshot"
        shutil.copytree(frozen / "pack", snapshot)
        prefix = [rows[m] for m in ir.MODULES[:ir.MODULES.index(module)]]
        files = {"query.ql": STAGE_ENTRY, "query.qll": ir.render_stage(prefix)}
        for name, content in files.items():
            (snapshot / name).write_text(content)
        left = cfg["max_tool_calls"] - sum(e["count"] for e in tools_used)
        data = model_input(frozen, ir, module, [r for m, r in rows.items() if m != module], files,
                           {"tools": left, "repairs": cfg["max_repair_attempts"] - summary["repairs"]}, feedback)
        receipt = {}
        trace_start, tools_start = len(trace), len(tools_used)
        check = {"module": module, "status": "running"}
        summary["attempts"].append(check)
        try:
            async with factory(snapshot, receipt, attempt / "mcp-stderr.txt") as context:
                response = await generate_with_tools(backend, prompt, data, trace, LibraryTools(context),
                                                     left, tools_used)
        finally:
            save(attempt / "trace.json", trace[trace_start:], plan.sensitive)
            save(attempt / "mcp.json", receipt, plan.sensitive)
            save(attempt / "tool-events.json", tools_used[tools_start:], plan.sensitive)
            usage = [e for e in trace if isinstance(e.get("response", {}).get("usage"), dict)]
            summary.update(model_requests=len(trace), model_tool_calls=sum(e["count"] for e in tools_used),
                           model_seconds=sum(e["seconds"] for e in trace), reported_tokens=token_totals(usage),
                           requests_without_usage=len(trace) - len(usage))
        output_text = None
        try:
            output_text = response_text(response)
            row = json_object(output_text)
            ir.validate_row(module, row)
        except ValueError as error:
            feedback = {"previous_output": output_text, "validation_error": str(error)}
            check.update(status="rejected", reason=str(error))
            save(attempt / "check.json", check)
            continue
        rows[module] = row
        prefix.append(row)
        (attempt / "accepted.qll").write_text(ir.render_stage(prefix))
        check["status"] = "passed"
        save(attempt / "row.json", row)
        save(attempt / "check.json", check)
        ordered = [rows[m] for m in ir.MODULES if m in rows]
        save(out / "rows.json", ordered)
        pending.pop(0)
        feedback = None
        if pending:
            continue
        n = len(summary["compiles"]) + 1
        candidate = out / f"candidate-{n}"
        shutil.copytree(frozen / "pack", candidate)
        query = candidate / "query.ql"
        query.write_text(ir.render_query(ordered))
        result = await compile_query(candidate)
        save(out / f"compile-{n}.json", result)
        summary["compiles"].append(result["status"])
        if result["status"] == "passed":
            shutil.copytree(candidate, out / "final")
            return
        locations = locate_errors(result, query)
        if not locations:
            raise RuntimeError(f"Cannot attribute compile failure to a row: {result['status']}")
        module = next(iter(locations))
        pending = [module]
        feedback = {"previous_row": rows[module], "compile_errors": locations[module]}


async def generate(case_dir, output_dir, *, env_file=None, mcp_entry=None, node=None):
    """Construct and compile one query, keeping the full request history beside its IR."""
    case_dir = Path(case_dir).resolve()
    out = Path(output_dir).resolve()
    frozen = case_dir / "frozen"
    ir = load_ir(case_dir)
    cfg = json.loads((frozen / "config.json").read_text())["generation"]
    gate = json.loads((case_dir / "history/gate.json").read_text())
    if not (gate["passed"] is True and gate["regression"] == 10 and gate["replay"] is True):
        raise ValueError("Manual IR must pass compilation, regression and replay before generation")
    manual_replay = json.loads((case_dir / "history/manual-replay.json").read_text())
    recorded = json.loads((case_dir / "freeze.json").read_text())["frozen_sha256"]
    if not manual_replay["passed"] or any(recorded.get(n) != h for n, h in manual_replay["generator_files"].items()):
        raise ValueError("Generator differs from the verified manual replay")
    try:
        from .providers import FailoverBackend, load_providers
        from .mcp_client import session_factory
    except ImportError as error:
        raise RuntimeError("Install generation dependencies from pipeline/requirements.txt") from error
    providers = load_providers(env_file or PROJECT / ".env", cfg["model"])
    if any(p.model != cfg["model"] for p in providers.profiles):
        raise ValueError("Configured provider model differs from frozen model")
    factory = session_factory(PROJECT, out / "mcp-tmp", cfg["timeout_seconds"],
                              mcp_entry=mcp_entry, node=node)
    out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    summary = {"case": case_dir.name, "status": "running", "current_module": None, "repairs": 0,
               "attempts": [], "compiles": [], "provider_events": providers.events,
               "providers": providers.public()}
    try:
        async with FailoverBackend(cfg, providers) as backend:
            await construct(frozen, out, ir, cfg, backend, factory, providers, summary)
        summary["published_query"] = str(publish_query(case_dir.name, out / "final"))
        summary["status"] = "passed"
    except asyncio.CancelledError:
        summary["status"] = "cancelled"
        raise
    except Exception as error:
        summary.update(status="failed", error=f"{type(error).__name__}: {error}")
    finally:
        summary["seconds"] = time.monotonic() - started
        summary = redact(summary, providers.sensitive)
        save(out / "summary.json", summary)
    return summary
