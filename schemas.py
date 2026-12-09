"""Tool schemas — what the LLM sees. Keep few and coarse (token economy)."""

TOOL_SCHEMAS = {
    "fs_map_query": {
        "name": "fs_map_query",
        "description": (
            "Query the semantic filesystem map. Modes: 'digest' (folder/volume "
            "summary: counts, sizes, top children), 'search' (find files by "
            "name/role/category — answers 'where is my file X'), 'stats'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["digest", "search", "stats"]},
                "path": {"type": "string", "description": "Folder/volume path for digest"},
                "query": {"type": "string", "description": "Search text for search mode"},
                "limit": {"type": "integer", "description": "Max rows (default 20)"},
            },
            "required": ["mode"],
        },
    },
    "fs_status": {
        "name": "fs_status",
        "description": "Steward status: volumes/free space, map coverage, policy preset, pending approvals, quarantine size.",
        "parameters": {"type": "object", "properties": {}},
    },
    "fs_policy": {
        "name": "fs_policy",
        "description": (
            "Standing policy: 'get' current config; 'preset' apply conservative/"
            "balanced/active; 'set' patch parameters (validated, new version+hash). "
            "Invariants (no hard-delete, PROTECTED never, cloud local-mutations never) "
            "cannot be overridden."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "preset", "set"]},
                "preset": {"type": "string"},
                "patch": {"type": "object", "description": "Partial policy parameters"},
            },
            "required": ["action"],
        },
    },
    "fs_plan_show": {
        "name": "fs_plan_show",
        "description": "Show a plan (groups, why, counts, bytes) or list pending plans. Phase 0: storage/inspection only.",
        "parameters": {
            "type": "object",
            "properties": {"plan_id": {"type": "string"}},
        },
    },
}
