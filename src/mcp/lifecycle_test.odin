// lifecycle_test.odin — Lifecycle, catalog, duplicate, and allocator checks at the
// checked registration seam.
package mcp_server

import "core:encoding/json"
import "core:mem"
import "core:testing"

import mcp "../../vendor/odin-mcp/mcp"

@(test)
register_tools_registers_catalog_rejects_duplicates_and_releases_allocations :: proc(t: ^testing.T) {
    defer free_all(context.temp_allocator)
    expected := [?]string{
        // Tier 1 — lint tools
        "lint_file",
        "lint_snippet",
        "lint_fix",
        "run_lint_denoise",
        "lint_workspace",
        "list_rules",
        "run_odin_check",
        // Tier 2 — code graph tools
        "get_symbol",
        "export_symbols",
        "get_dna_context",
        "get_impact_radius",
        "find_allocators",
        "find_all_references",
        "rename_symbol",
        "get_callers",
        "get_callees",
        "search_symbols",
        "get_ownership",
        "get_floorplan_data",
        "generate_floorplan",
    }

    track: mem.Tracking_Allocator
    mem.tracking_allocator_init(&track, context.allocator)
    defer mem.tracking_allocator_destroy(&track)

    s: mcp.Server
    init_err := mcp.init(&s, mcp.Server_Config{name = "olt", version = "test"}, mem.tracking_allocator(&track))
    testing.expect_value(t, init_err, mcp.Init_Error.None)
    if init_err != .None {
        return
    }
    defer mcp.destroy(&s)

    failure, ok := register_tools(&s)
    testing.expect(t, ok, "the full tool catalog must register")
    testing.expect_value(t, failure.code, mcp.Registration_Error.None)
    testing.expect_value(t, failure.tool_name, "")
    testing.expect_value(t, len(s.tools), len(expected))

    ctx := mcp.Request_Context{allocator = context.temp_allocator}
    list_request := `{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}`
    response, status := mcp.dispatch(&s, transmute([]u8)list_request, &ctx)
    testing.expect_value(t, status, mcp.Dispatch_Status.Ok)

    value, parse_err := json.parse_string(response, allocator = context.temp_allocator)
    testing.expect_value(t, parse_err, nil)
    if parse_err != nil {
        return
    }
    root, root_ok := value.(json.Object)
    testing.expect(t, root_ok, "tools/list response must be a JSON object")
    if !root_ok {
        return
    }
    result, result_ok := root["result"].(json.Object)
    testing.expect(t, result_ok, "tools/list response must contain result")
    if !result_ok {
        return
    }
    tools, tools_ok := result["tools"].(json.Array)
    testing.expect(t, tools_ok, "tools/list result must contain tools")
    if !tools_ok {
        return
    }
    testing.expect_value(t, len(tools), len(expected))
    for item, i in tools {
        tool_obj, tool_ok := item.(json.Object)
        testing.expect(t, tool_ok, "each listed tool must be a JSON object")
        if !tool_ok || i >= len(expected) {
            continue
        }
        name, name_ok := tool_obj["name"].(json.String)
        testing.expect(t, name_ok, "each listed tool must have a name")
        if name_ok {
            testing.expect_value(t, string(name), expected[i])
        }
    }

    dup_failure, dup_ok := register_tools(&s)
    testing.expect(t, !dup_ok, "a second registration must be rejected")
    testing.expect_value(t, dup_failure.code, mcp.Registration_Error.Duplicate_Name)
    testing.expect_value(t, dup_failure.tool_name, expected[0])

    mcp.destroy(&s)
    testing.expect_value(t, track.current_memory_allocated, i64(0))
}
