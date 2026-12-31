// lifecycle.odin — Checked registration seam for the olt MCP tool catalog.
package mcp_server

import mcp "../../vendor/odin-mcp/mcp"

// Registration_Failure names the tool that failed checked registration and why.
// Current tool names are string literals, so tool_name has static storage.
Registration_Failure :: struct {
    tool_name: string,
    code:      mcp.Registration_Error,
}

// register_tools registers the current 20-tool catalog once, in order, stopping
// at the first failure. The caller keeps ownership of the server.
register_tools :: proc(s: ^mcp.Server) -> (failure: Registration_Failure, ok: bool) {
    factories := [?]proc() -> mcp.Tool{
        // Tier 1 — lint tools
        make_lint_file_tool,
        make_lint_snippet_tool,
        make_lint_fix_tool,
        make_run_lint_denoise_tool,
        make_lint_workspace_tool,
        make_list_rules_tool,
        make_run_odin_check_tool,
        // Tier 2 — code graph tools (require --export-symbols first)
        make_get_symbol_tool,
        make_export_symbols_tool,
        make_get_dna_context_tool,
        make_get_impact_radius_tool,
        make_find_allocators_tool,
        make_find_all_references_tool,
        make_rename_symbol_tool,
        make_get_callers_tool,
        make_get_callees_tool,
        make_search_symbols_tool,
        make_get_ownership_tool,
        make_get_floorplan_data_tool,
        make_generate_floorplan_tool,
    }

    for factory in factories {
        tool := factory()
        code := mcp.register_tool(s, tool)
        if code != .None {
            return Registration_Failure{tool_name = tool.defn.name, code = code}, false
        }
    }
    return {}, true
}
