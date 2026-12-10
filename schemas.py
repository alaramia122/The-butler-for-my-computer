"""Tool schemas — what the LLM sees. Few and coarse (token economy)."""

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
        "description": "Steward status: volumes/free space, map coverage, policy, pending approvals, quarantine, token usage.",
        "parameters": {"type": "object", "properties": {}},
    },
    "fs_policy": {
        "name": "fs_policy",
        "description": (
            "Standing policy: 'get'; 'preset' conservative/balanced/active; "
            "'set' patch parameters (validated, new version+hash; queued AUTO "
            "plans become stale). Invariants cannot be overridden."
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
        "description": "Show one plan (groups, why, ops counts, hash, status) or list recent plans.",
        "parameters": {
            "type": "object",
            "properties": {"plan_id": {"type": "string"}},
        },
    },
    "fs_classify_pending": {
        "name": "fs_classify_pending",
        "description": (
            "Classify the unknown-file queue via the cheap classifier model "
            "(batches of 40, confident answers become deterministic rules). "
            "Call once per scheduled run; do not loop."
        ),
        "parameters": {
            "type": "object",
            "properties": {"budget": {"type": "integer", "description": "Max files (default 1500)"}},
        },
    },
    "fs_plan_propose": {
        "name": "fs_plan_propose",
        "description": (
            "Architect pass: compact digest -> strong model -> validated PENDING "
            "plan. Returns the approval-request message to send to the user "
            "verbatim. One call; never invent operations outside the plan."
        ),
        "parameters": {
            "type": "object",
            "properties": {"origin": {"type": "string", "enum": ["weekly", "user"]}},
        },
    },
    "fs_plan_patch": {
        "name": "fs_plan_patch",
        "description": (
            "Apply the user's counter-instructions to a plan as STRUCTURED intent "
            "(translate free text yourself): exclude_groups/only_groups, "
            "change_dst {group: path}, change_age {group: days}, override "
            "{path_pattern, directive, note}. New hash -> re-approval required."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string"},
                "intent": {"type": "object"},
            },
            "required": ["plan_id", "intent"],
        },
    },
    "fs_approve": {
        "name": "fs_approve",
        "description": (
            "Record the user's approval. Only call on an explicit user 'yes' "
            "quoting the plan id. groups=[...] for partial approval; "
            "cloud_word=true ONLY if the user literally said 'approve cloud <id>'. "
            "'emergency' resolves the active emergency plan."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string"},
                "groups": {"type": "array", "items": {"type": "string"}},
                "cloud_word": {"type": "boolean"},
            },
            "required": ["plan_id"],
        },
    },
    "fs_veto": {
        "name": "fs_veto",
        "description": "Reject a plan on the user's explicit 'no' (reason kept for learning).",
        "parameters": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["plan_id"],
        },
    },
    "fs_undo": {
        "name": "fs_undo",
        "description": (
            "Undo: entry_id restores one quarantined file; plan_id reverts a "
            "whole executed plan from the journal (within retention)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string"},
                "entry_id": {"type": "integer"},
            },
        },
    },
    "fs_onboard": {
        "name": "fs_onboard",
        "description": (
            "Advance the setup wizard with the user's answer (one step per call). "
            "Returns the next question to relay verbatim. Use for /setup."
        ),
        "parameters": {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        },
    },
    "os_tuner": {
        "name": "os_tuner",
        "description": (
            "OS settings from the ALLOWLIST catalog only: list / read / apply / "
            "rollback / script (admin .ps1 for the user) / grant / revoke "
            "(helper standing permissions). Confirm with the user before apply. "
            "Known-folder redirects check OneDrive KFM conflicts."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["list", "read", "apply", "rollback", "script",
                                    "grant", "revoke"]},
                "item_id": {"type": "string"},
                "target": {"description": "Target path or parameter object"},
                "scope": {"type": "string", "enum": ["user", "admin"]},
                "days": {"type": "number", "description": "Permission TTL for grant"},
            },
            "required": ["action"],
        },
    },
    "fs_cloud": {
        "name": "fs_cloud",
        "description": (
            "Cloud plane (OneDrive/Google Drive/Yandex.Disk): status / "
            "connect_start+connect_poll (OneDrive device code) / connect_token / "
            "disconnect / sync (API inventory) / plan (ASK-only cloud plan from "
            "candidates) / execute (requires 'approve cloud'). Local sync folders "
            "are NEVER mutated."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["status", "connect_start", "connect_poll",
                                    "connect_token", "disconnect", "sync", "plan",
                                    "execute"]},
                "service": {"type": "string", "enum": ["onedrive", "gdrive", "yadisk"]},
                "client_id": {"type": "string"},
                "access_token": {"type": "string"},
                "candidates": {"type": "array", "items": {"type": "object"},
                               "description": "[{remote_id,path,size,action:trash|download,dst?,group?}]"},
                "rationale": {"type": "object"},
                "plan_id": {"type": "string"},
            },
            "required": ["action"],
        },
    },
}
