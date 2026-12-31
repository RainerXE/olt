#!/usr/bin/env python3
"""Verify the real olt MCP binary across legacy and modern protocol eras."""

import json
import platform
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODERN_VERSION = "2026-07-28"
LEGACY_VERSION = "2025-11-25"
META = "io.modelcontextprotocol"
LINT_KEYS = {"file", "line", "col", "severity", "code", "message", "symbol"}
FAIL_FIXTURE = REPO_ROOT / "tests" / "C002_COR_POINTER" / "c002_fixture_fail.odin"


def fail(message):
    raise AssertionError(message)


def modern_meta():
    return {
        f"{META}/protocolVersion": MODERN_VERSION,
        f"{META}/clientInfo": {"name": "m6-compat", "version": "1.0"},
        f"{META}/clientCapabilities": {},
    }


def default_binary():
    plat_map = {
        "Darwin-arm64": "macos-arm64",
        "Darwin-x86_64": "macos-x86_64",
        "Linux-x86_64": "linux-x86_64",
        "Linux-aarch64": "linux-arm64",
    }
    plat = plat_map.get(f"{platform.system()}-{platform.machine()}", "")
    if plat:
        candidate = REPO_ROOT / "artifacts" / plat / "olt-mcp"
        if candidate.is_file():
            return candidate
    candidates = sorted((REPO_ROOT / "artifacts").glob("*/olt-mcp"))
    if len(candidates) == 1:
        return candidates[0]
    fail(f"expected one olt-mcp artifact, found: {candidates}")


def export_graph(olt_binary, destination):
    command = [
        str(olt_binary),
        str(REPO_ROOT / "src" / "core"),
        "--export-symbols",
        "--db",
        str(destination),
    ]
    result = subprocess.run(
        command,
        cwd=destination.parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
    )
    if result.returncode != 0 or not destination.is_file():
        output = (result.stdout + result.stderr).decode("utf-8", "replace")
        fail(f"graph export failed with exit {result.returncode}:\n{output[-4000:]}")


class MCPClient:
    def __init__(self, binary):
        self._stderr = tempfile.TemporaryFile()
        self._proc = subprocess.Popen(
            [str(binary)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            cwd=REPO_ROOT,
        )
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()

    def _read_stdout(self):
        for line in self._proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _stderr_text(self):
        self._stderr.seek(0)
        return self._stderr.read().decode("utf-8", "replace")[-4000:]

    def _write(self, message):
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        self._proc.stdin.write(payload)
        self._proc.stdin.flush()

    def call(self, request_id, method, params):
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        try:
            line = self._lines.get(timeout=60)
        except queue.Empty:
            fail(f"timed out waiting for {request_id}; stderr:\n{self._stderr_text()}")
        if line is None:
            fail(f"server closed stdout during {request_id}; stderr:\n{self._stderr_text()}")
        try:
            response = json.loads(line)
        except json.JSONDecodeError as error:
            fail(f"invalid JSON response to {request_id}: {error}: {line!r}")
        if response.get("id") != request_id:
            fail(f"response id mismatch for {request_id}: {response}")
        return response

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    def close(self):
        try:
            self._proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)
        self._reader.join(timeout=1)
        self._stderr.close()
        return self._proc.returncode


def tool_payload(response, era):
    if "error" in response:
        fail(f"{era} tool call returned an RPC error: {response}")
    result = response.get("result", {})
    if era == "modern":
        if result.get("resultType") != "complete":
            fail(f"modern resultType missing or wrong: {response}")
    elif "resultType" in result:
        fail(f"legacy result unexpectedly gained resultType: {response}")
    if result.get("isError") is not False:
        fail(f"{era} tool result is an error: {response}")
    content = result.get("content", [])
    if not content or content[0].get("type") != "text":
        fail(f"{era} tool result has no text content: {response}")
    try:
        return json.loads(content[0]["text"])
    except (KeyError, json.JSONDecodeError) as error:
        fail(f"{era} tool text is not structured JSON: {error}: {content[0]}")


def search_symbols(client, request_id, era, graph_db, limit):
    params = {
        "name": "search_symbols",
        "arguments": {"query": "run", "limit": limit, "db_path": str(graph_db)},
    }
    if era == "modern":
        params["_meta"] = modern_meta()
    response = client.call(request_id, "tools/call", params)
    return tool_payload(response, era)


def check_search_era(client, era, graph_db):
    baseline = search_symbols(client, f"m6-{era}-search-all", era, graph_db, 100)
    limited = search_symbols(client, f"m6-{era}-search-one", era, graph_db, 1)
    if baseline.get("count", 0) <= 1 or len(baseline.get("symbols", [])) <= 1:
        fail(f"{era} search fixture needs multiple matches: {baseline}")
    if limited.get("count") != 1 or len(limited.get("symbols", [])) != 1:
        fail(f"{era} numeric limit was not honored: {limited}")
    if limited["symbols"][0].get("name") != baseline["symbols"][0].get("name"):
        fail(f"{era} limited search changed ranking: {limited} versus {baseline}")
    print(f"ok: {era} search_symbols honors numeric limit=1")


def check_lint_era(client, era, source):
    params = {
        "name": "lint_snippet",
        "arguments": {"source": source, "filename": "m6-fixture.odin", "format": "lint"},
    }
    if era == "modern":
        params["_meta"] = modern_meta()
    response = client.call(f"m6-{era}-lint", "tools/call", params)
    payload = tool_payload(response, era)
    if not isinstance(payload, list) or not payload:
        fail(f"{era} lint fixture returned no diagnostics: {payload}")
    for diagnostic in payload:
        if set(diagnostic) != LINT_KEYS:
            fail(f"{era} diagnostic keys changed: {diagnostic}")
        if not isinstance(diagnostic["line"], int) or diagnostic["line"] <= 0:
            fail(f"{era} diagnostic line is invalid: {diagnostic}")
        if not isinstance(diagnostic["code"], str) or not diagnostic["code"].startswith("C"):
            fail(f"{era} diagnostic code is invalid: {diagnostic}")
        if not isinstance(diagnostic["message"], str) or not diagnostic["message"]:
            fail(f"{era} diagnostic message is invalid: {diagnostic}")
    print(f"ok: {era} lint_snippet preserves structured diagnostic fields")


def main():
    # Preserve the olt-mcp symlink name: argv[0] selects MCP mode.
    binary = Path(sys.argv[1]).absolute() if len(sys.argv) > 1 else default_binary()
    if not binary.is_file():
        fail(f"MCP binary not found: {binary}")
    olt_binary = binary.with_name("olt")
    if not olt_binary.is_file():
        fail(f"olt binary not found beside {binary}: {olt_binary}")
    source = FAIL_FIXTURE.read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="olt-m6-mcp-") as temporary:
        graph_db = Path(temporary) / "graph.db"
        export_graph(olt_binary, graph_db)
        client = MCPClient(binary)
        returncode = 0
        try:
            discovered = client.call(
                "m6-discover",
                "server/discover",
                {"_meta": modern_meta()},
            )
            discover_result = discovered.get("result", {})
            if discover_result.get("resultType") != "complete":
                fail(f"modern discover failed: {discovered}")
            versions = discover_result.get("supportedVersions", [])
            if MODERN_VERSION not in versions or LEGACY_VERSION not in versions:
                fail(f"discover versions are incomplete: {discovered}")
            print("ok: modern server/discover advertises both protocol generations")

            initialized = client.call(
                "m6-legacy-initialize",
                "initialize",
                {
                    "protocolVersion": LEGACY_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "m6-compat", "version": "1.0"},
                },
            )
            legacy_result = initialized.get("result", {})
            if legacy_result.get("protocolVersion") != LEGACY_VERSION:
                fail(f"legacy initialize failed: {initialized}")
            if "resultType" in legacy_result:
                fail(f"legacy initialize gained modern fields: {initialized}")
            client.notify("notifications/initialized", {})
            print("ok: legacy initialize works after modern discover")

            check_search_era(client, "modern", graph_db)
            check_search_era(client, "legacy", graph_db)
            check_lint_era(client, "modern", source)
            check_lint_era(client, "legacy", source)
        finally:
            returncode = client.close()
        if returncode != 0:
            fail(f"MCP server exited {returncode} after EOF")

    print("M6 real-binary MCP compatibility tests passed")


if __name__ == "__main__":
    main()
