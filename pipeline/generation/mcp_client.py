"""Read-only adapter to the actual development MCP tools, isolated for this A/B."""

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import json
from pathlib import Path
import re
import os
import shutil
from urllib.parse import unquote, urlsplit
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .protocol import CPP_ALL_VERSION, MCPError, NAMES, TOOL_POLICY


PACK_FILES = ("qlpack.yml", "codeql-pack.lock.yml", "query.ql", "query.qll")


def cpp_all_root():
    return (Path.home() / ".codeql/packages/codeql/cpp-all" / CPP_ALL_VERSION).resolve()


class DevelopmentMCP:
    def __init__(self, session, directory, timeout, receipt):
        self.session, self.directory, self.timeout, self.receipt = session, directory.resolve(), timeout, receipt
        self.files = {name: (self.directory / name).read_bytes() for name in PACK_FILES}
        self.diagnostics = {}

    def unchanged(self):
        try:
            if any((self.directory / name).read_bytes() != data for name, data in self.files.items()):
                raise MCPError("read-only candidate changed during its MCP session")
        except OSError as error:
            raise MCPError(f"candidate read failed: {error}") from error

    async def request(self, operation, arguments=None, *, actor="harness", parse=False):
        event = {"operation": operation, "arguments": arguments, "actor": actor, "status": "running"}
        self.receipt["calls"].append(event)
        started = time.monotonic()
        try:
            self.unchanged()
            if operation == "initialize":
                pending = self.session.initialize()
            elif operation == "list_tools":
                pending = self.session.list_tools()
            else:
                pending = self.session.call_tool(operation, arguments)
            result = await asyncio.wait_for(pending, self.timeout)
            event["result"] = result.model_dump(mode="json", exclude_none=True)
            if getattr(result, "isError", False):
                raise MCPError(f"{operation} returned isError: {event['result']}")
            value = event["result"]
            if parse:
                text = "\n".join(item.text for item in result.content if item.type == "text")
                value = json.loads(text)
            event["status"] = "passed"
            return value
        except asyncio.CancelledError:
            event.update(status="cancelled", error="cancelled")
            raise
        except Exception as error:
            event.update(status="failed", error=f"{type(error).__name__}: {error}")
            raise MCPError(f"MCP {operation} failed: {error}") from error
        finally:
            event["seconds"] = time.monotonic() - started

    def definition_sources(self, locations):
        sources = []
        library = cpp_all_root()
        items = locations if isinstance(locations, list) else [locations]
        for item in items[:5]:
            if not isinstance(item, dict):
                continue
            uri = urlsplit(item.get("uri", item.get("targetUri", "")))
            if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
                continue
            path = Path(unquote(uri.path)).resolve()
            if path not in {self.directory / "query.ql", self.directory / "query.qll"} and not path.is_relative_to(library):
                continue
            position = item.get("range", item.get("targetSelectionRange", {})).get("start", {})
            line = position.get("line")
            if type(line) is not int or line < 0 or path.suffix not in (".ql", ".qll"):
                continue
            try:
                with path.open(encoding="utf-8") as source:
                    excerpt = []
                    for index, text in enumerate(source):
                        if index >= line + 16:
                            break
                        if index >= max(0, line - 4):
                            excerpt.append(text)
                sources.append({"uri": path.as_uri(), "start_line": max(0, line - 4),
                                "text": "".join(excerpt)[:8000]})
            except OSError:
                continue
        return sources

    async def start(self):
        await self.request("initialize")
        tools = await self.request("list_tools")
        if not set(NAMES) <= {tool["name"] for tool in tools["tools"]}:
            raise MCPError("development MCP is missing required read-only tools")
        self.diagnostics = {"status": "not_requested", "reason": TOOL_POLICY["diagnostics"]}
        self.receipt["diagnostics"] = self.diagnostics

    def arguments(self, name, arguments):
        if name not in NAMES or not isinstance(arguments, dict):
            raise ValueError("only the three declared read-only development MCP tools are allowed")
        if name == "search_ql_code":
            if set(arguments) != {"pattern"}:
                raise ValueError("search takes pattern only; library root and limits are fixed")
            pattern = arguments["pattern"]
            if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > 128 or "\x00" in pattern:
                raise ValueError("pattern must be a nonempty literal of at most 128 characters")
            return {"pattern": re.escape(pattern), "paths": [str(cpp_all_root())],
                    "includeExtensions": [".qll"], "caseSensitive": False, "contextLines": 6, "maxResults": 10}
        if set(arguments) != {"file_path", "line", "character"}:
            raise ValueError("LSP tools require file_path, line, character only")
        if arguments["file_path"] not in ("query.ql", "query.qll"):
            raise ValueError("use file query.ql/query.qll and integer line/character only")
        line, character = arguments["line"], arguments["character"]
        lines = self.files[arguments["file_path"]].decode("utf-8").split("\n")
        if type(line) is not int or type(character) is not int or not 0 <= line < len(lines):
            raise ValueError("invalid 0-based source position")
        boundaries = {0}
        offset = 0
        for char in lines[line].rstrip("\r"):
            offset += len(char.encode("utf-16-le")) // 2
            boundaries.add(offset)
        if character not in boundaries:
            raise ValueError("character must be a UTF-16 character boundary within the line")
        return {"file_path": str(self.directory / arguments["file_path"]),
                "line": line, "character": character, "workspace_uri": str(self.directory)}

    async def invoke(self, name, arguments):
        result = await self.request(name, self.arguments(name, arguments), actor="model", parse=True)
        if not isinstance(result, dict):
            raise MCPError("expected structured development MCP result")
        if name == "search_ql_code":
            if not isinstance(result.get("results"), list) or len(result["results"]) > 10:
                raise MCPError("invalid source search result")
            return {**result, "pack": "codeql/cpp-all", "version": CPP_ALL_VERSION}
        if name == "codeql_lsp_completion":
            if not isinstance(result.get("items"), list):
                raise MCPError("invalid completion result")
            return {"completionCount": result.get("completionCount"), "lsp_completeness": "not_exposed_by_server",
                    "items": [{key: item[key] for key in ("label", "kind", "detail", "documentation") if key in item}
                              for item in result["items"]]}
        locations = result.get("locations")
        if not isinstance(locations, list):
            raise MCPError("invalid definition result")
        normalized = [{"uri": item["uri"], "range": {"start": {"line": item["startLine"] - 1}}}
                      for item in locations]
        return {**result, "location_lines": "1-based", "sources": self.definition_sources(normalized)}


@asynccontextmanager
async def mcp_session(directory, executable, entry, timeout, receipt, stderr_path, *, launch=None):
    if launch is None:
        raise MCPError("Pass an explicit development MCP launch configuration via launch=; no implicit configuration is read")
    if (not isinstance(launch, dict) or not isinstance(launch.get("command"), str)
            or not launch["command"].strip() or not isinstance(launch.get("args"), list)
            or not launch["args"] or not all(isinstance(argument, str) for argument in launch["args"])
            or not isinstance(launch.get("env"), dict)
            or not all(isinstance(key, str) and isinstance(value, str) for key, value in launch["env"].items())):
        raise MCPError("Invalid development MCP launch configuration: command, args and string-valued env are required")
    if Path(launch["args"][0]).resolve() != entry.resolve():
        raise MCPError("MCP entry differs from frozen client configuration")
    env = {**launch["env"], "CODEQL_PATH": executable, "CODEQL_MCP_WORKSPACE": str(directory.resolve())}
    params = StdioServerParameters(command=launch["command"], args=launch["args"], cwd=str(directory), env=env)
    receipt.update(directory=str(directory.resolve()), status="starting", calls=[], close_status="pending",
                   launch={"command": params.command, "args": params.args, "cwd": params.cwd, "env": env})
    started = time.monotonic()
    pending_error = None
    try:
        with stderr_path.open("w", encoding="utf-8") as log:
            async with stdio_client(params, errlog=log) as (reader, writer):
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=timeout)) as session:
                    try:
                        client = DevelopmentMCP(session, directory, timeout, receipt)
                        await client.start()
                        receipt.update(startup_seconds=time.monotonic() - started, status="ready")
                        yield client
                        client.unchanged()
                    except BaseException as error:
                        pending_error = error
        receipt["close_status"] = "closed"
        if pending_error is not None:
            raise pending_error
        receipt["status"] = "closed"
    except asyncio.CancelledError:
        receipt.update(status="cancelled", error="cancelled")
        raise
    except Exception as error:
        receipt.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise MCPError(f"development MCP session failed: {error}") from error
    finally:
        receipt["seconds"] = time.monotonic() - started


def session_factory(project, temp_dir, timeout, *, mcp_entry=None, node=None):
    """Use the installed development MCP entry with a separate workspace per stage."""
    config_file = project / ".vscode/mcp.json"
    configured = {}
    if config_file.is_file():
        configured = json.loads(config_file.read_text())["servers"]["ql-mcp"]
    args = configured.get("args", [])
    entry_name = mcp_entry or os.getenv("MCP_SERVER_ENTRY") or (args[0] if args else None)
    if not entry_name:
        raise ValueError("Set MCP_SERVER_ENTRY to the installed development MCP JavaScript entry")
    entry = (project / entry_name).resolve()
    if not entry.is_file():
        raise ValueError(f"Missing development MCP entry: {entry}. Set MCP_SERVER_ENTRY")
    executable = os.getenv("CODEQL_PATH") or shutil.which("codeql") or configured.get(
        "env", {}).get("CODEQL_PATH", "/usr/local/codeql/codeql")
    command = shutil.which(str(node or os.getenv("MCP_NODE") or configured.get("command", "node")))
    if not command or not shutil.which(executable):
        raise ValueError("Install Node and CodeQL, or set MCP_NODE and CODEQL_PATH")
    launch = {"command": command, "args": [str(entry), *args[1:]],
              "env": {"CODEQL_PATH": executable, "CODEQL_MCP_TMP_DIR": str(temp_dir.resolve()),
                      "TRANSPORT_MODE": "stdio"}}

    def session(snapshot, receipt, stderr_path):
        temp_dir.mkdir(parents=True, exist_ok=True)
        return mcp_session(snapshot, executable, entry, timeout, receipt, stderr_path, launch=launch)
    return session
