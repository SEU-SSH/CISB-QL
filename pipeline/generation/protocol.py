"""Responses parsing and bounded tool conversation shared by previews and runs."""

from copy import deepcopy
import asyncio
import json
import time


CPP_ALL_VERSION = "12.4.0"
NAMES = ("search_ql_code", "codeql_lsp_completion", "codeql_lsp_definition")
TOOL_POLICY = {
    "tools": list(NAMES), "search_root": f"codeql/cpp-all@{CPP_ALL_VERSION}",
    "search": {"literal": True, "case_sensitive": False, "max_results": 10, "context_lines": 6},
    "completion": "native result; retain full documentation, drop insertText; no paging or deduplication",
    "diagnostics": "CLI only; native virtual-document diagnostics cannot reliably resolve pack imports",
    "candidate": "read-only; isolated MCP process per candidate",
}


def model_tools():
    position = {"file_path": {"type": "string", "enum": ["query.ql", "query.qll"]},
                "line": {"type": "integer", "minimum": 0, "description": "0-based source line"},
                "character": {"type": "integer", "minimum": 0, "description": "0-based UTF-16 offset"}}
    tools = []
    for name in NAMES:
        fields = position
        description = f"{name} on the read-only candidate in tool_context; workspace is set by the adapter."
        if name == "search_ql_code":
            fields = {"pattern": {"type": "string", "minLength": 1, "maxLength": 128}}
            description = (f"Find literal API names or source fragments in cpp-all {CPP_ALL_VERSION}. The adapter escapes "
                           "regex syntax and fixes the library directory. Case-insensitive; at most ten hits "
                           "with nearby source. Narrow the pattern if truncated. No source position required.")
        tools.append({"type": "function", "name": name, "description": description,
                      "parameters": {"type": "object", "properties": fields,
                                     "required": list(fields), "additionalProperties": False}})
    return tools


class BackendError(Exception):
    pass


def redact(value, sensitive):
    if isinstance(value, str):
        for secret in sensitive:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [redact(item, sensitive) for item in value]
    if isinstance(value, dict):
        return {redact(key, sensitive): redact(item, sensitive) for key, item in value.items()}
    return value


def validate_response(response):
    if response.get("object") != "response" or not isinstance(response.get("output"), list):
        raise BackendError("model_protocol_error: expected a Responses output list")
    if response.get("error") or response.get("status") not in ("completed", "incomplete"):
        raise BackendError(f"model_response_error: status={response.get('status')}; error={response.get('error')}")


def response_text(response):
    validate_response(response)
    if response["status"] != "completed":
        details = response.get("incomplete_details") or {}
        raise ValueError(f"incomplete response: {details.get('reason', 'unknown')}")
    parts = []
    for item in response["output"]:
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message" or item.get("role") != "assistant":
            raise ValueError("expected final text, without tool calls or other output items")
        if item.get("status") != "completed":
            raise ValueError("incomplete output message")
        for content in item.get("content", []):
            if content.get("type") != "output_text" or not isinstance(content.get("text"), str):
                raise ValueError("expected output_text, without refusal or other content")
            parts.append(content["text"])
    if not parts or not "".join(parts).strip():
        raise ValueError("missing response text")
    return "".join(parts)


def json_object(text):
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON field: {key}")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f"invalid JSON constant: {value}")

    result = json.loads(text, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    if not isinstance(result, dict):
        raise ValueError("expected a JSON object")
    return result


def token_totals(events):
    if not events:
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    usages = [event.get("response", {}).get("usage") for event in events]
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if any(not isinstance(usage, dict) or any(type(usage.get(key)) is not int for key in fields)
           for usage in usages):
        return None
    return {key: sum(usage[key] for usage in usages) for key in fields}



class MCPError(Exception):
    pass


async def generate_with_tools(backend, prompt, payload, trace, context, budget, tool_events):
    inputs = [{"role": "user", "content": json.dumps(payload, ensure_ascii=True)}]
    if context is None:
        return await backend.generate(prompt, inputs, trace)
    used = 0
    call_ids = set()
    for _ in range(budget + 1):
        response = await backend.generate(prompt, inputs, trace, tools=model_tools(),
                                          tool_choice="auto" if used < budget else "none")
        calls = [item for item in response["output"] if item.get("type") == "function_call"]
        if response["status"] != "completed" or not calls:
            return response
        ids = [call.get("call_id") for call in calls]
        if (used + len(calls) > budget or any(not isinstance(value, str) or not value for value in ids)
                or len(set(ids)) != len(ids) or call_ids.intersection(ids)):
            tool_events.append({"status": "rejected", "reason": "tool budget exceeded or invalid/duplicate call_id",
                                "requested_calls": calls, "count": 0})
            return response
        call_ids.update(ids)
        inputs.extend(deepcopy(response["output"]))
        for call in calls:
            used += 1
            event = {"call": call, "context": str(context.directory), "count": 1, "status": "running"}
            tool_events.append(event)
            started = time.monotonic()
            try:
                arguments = json_object(call.get("arguments", ""))
                result = await context.invoke(call.get("name"), arguments)
                event["status"] = "passed"
            except (ValueError, TypeError) as error:
                result = {"error": "invalid_tool_arguments", "message": str(error)}
                event["status"] = "invalid_arguments"
            except (MCPError, asyncio.CancelledError) as error:
                event.update(status="failed", error=f"{type(error).__name__}: {error}")
                raise
            finally:
                event["seconds"] = time.monotonic() - started
            event["result"] = result
            inputs.append({"type": "function_call_output", "call_id": call["call_id"],
                           "output": json.dumps({"result": result, "tool_calls_remaining": budget - used})})
    return response
