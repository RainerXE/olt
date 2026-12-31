/*
	olt MCP Server
	File: src/mcp/main.odin

	Exposes olt analysis as MCP tools for Claude Code and other
	MCP clients. Built as a standalone executable with pure Odin — no
	Node.js or external runtime required.

	Build:
	    ./scripts/build_mcp.sh  →  artifacts/olt-mcp

	Claude Code registration (~/.claude/mcp_servers.json or project .mcp.json):
	    {
	      "mcpServers": {
	        "olt": {
	          "command": "/path/to/artifacts/olt-mcp",
	          "args": []
	        }
	      }
	    }

	Tools exposed (Tier 1 — lint):
	    lint_file            — run all rules on a file, return diagnostics JSON
	    lint_snippet         — run all rules on in-memory source text
	    lint_fix             — return proposed fixes for a file (no disk writes)
	    run_lint_denoise     — structured fix objects for AI fix loop
	    lint_workspace       — batch lint an entire directory, return all diagnostics
	    list_rules           — return the full rule catalog as JSON
	    run_odin_check       — run `odin check` and return compiler diagnostics as JSON

	Tools exposed (Tier 2 — code graph, requires --export-symbols first):
	    get_symbol           — symbol lookup in code graph
	    export_symbols       — run DNA export pipeline, write graph db + symbols.json
	    get_dna_context      — callers + callees + memory role for a proc
	    get_impact_radius    — transitive impact analysis
	    find_allocators      — all allocator-role procedures
	    find_all_references  — all call sites for a symbol (rename foundation)
	    get_callers          — all direct callers of a proc (LSP incoming calls)
	    get_callees          — all direct callees of a proc (LSP outgoing calls)
	    get_floorplan_data   — same JSON dataset as `olt floorplan --json`
	    generate_floorplan   — write the self-contained HTML map, return path/summary
*/
package mcp_server

import "core:fmt"

import mcp  "../../vendor/odin-mcp/mcp"
import core "../core"

// Package-level tree-sitter parser — initialised once in main, reused across all tool calls.
_ts_parser: core.TreeSitterASTParser
_ts_ready:  bool

// mcp_run is the MCP server entry point, called from src/main.odin.
mcp_run :: proc() -> int {
    p, ok := core.initTreeSitterParser()
    if !ok {
        fmt.eprintln("olt: MCP mode: failed to initialise tree-sitter parser")
        return 1
    }
    _ts_parser = p
    _ts_ready  = true

    s: mcp.Server
    init_err := mcp.init(&s, mcp.Server_Config{
        name    = "olt",
        version = core.ODIN_LINT_VERSION,
    }, context.allocator)
    if init_err != .None {
        fmt.eprintfln("olt: MCP mode: failed to initialise server: %v", init_err)
        return 1
    }
    defer mcp.destroy(&s)

    if failure, registered := register_tools(&s); !registered {
        fmt.eprintfln("olt: MCP mode: failed to register tool %q: %v", failure.tool_name, failure.code)
        return 1
    }

    mcp.serve_stdio(&s) // blocks until stdin EOF
    return 0
}
