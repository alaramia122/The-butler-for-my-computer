"""fs-butler admin-helper — elevated service for allowlist catalog ops only.

Trust ladder (§13.3): level 0 manual .ps1 (default) -> level 1 this helper
with per-item standing permissions -> level 2 autonomy inside the catalog.
The agent NEVER elevates itself; the user installs the helper once, elevated.
"""
