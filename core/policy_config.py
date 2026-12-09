"""Standing Policy — versioned, hash-bound, configurable data (§14).

Channels: chat tool fs_policy, /policy, presets, direct policy.json edit.
Invariants no config can break: no hard-delete, PROTECTED never, local
mutations in CLOUD_SYNCED never, retention >= 7 days, caps > 0.
"""

from __future__ import annotations

import hashlib
import json
import copy
from pathlib import Path

PRESETS_DIR = Path(__file__).parent.parent / "presets"
ALLOWED_ACTIONS = {"trash", "move", "rmdir"}
KNOWN_CLASSES = {"duplicates", "empty_dirs", "junk_files", "old_downloads", "user_temp"}


def _hash(policy: dict) -> str:
    body = {k: v for k, v in policy.items() if k not in ("hash", "version")}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def validate(policy: dict) -> list[str]:
    errors = []
    if policy.get("retention_days", 30) < 7:
        errors.append("retention_days must be >= 7 (invariant)")
    if policy.get("max_ops_per_day", 0) <= 0 or policy.get("max_bytes_per_day", 0) <= 0:
        errors.append("daily caps must be positive (invariant)")
    for name, cls in (policy.get("classes") or {}).items():
        if name not in KNOWN_CLASSES:
            errors.append(f"unknown class {name}")
        if cls.get("action") not in ALLOWED_ACTIONS:
            errors.append(f"class {name}: action must be one of {sorted(ALLOWED_ACTIONS)} "
                          "(hard-delete is never allowed)")
    return errors


def load(data_dir) -> dict:
    p = Path(data_dir) / "policy.json"
    if not p.exists():
        return ensure_policy(data_dir)
    return json.loads(p.read_text(encoding="utf-8"))


def save(data_dir, policy: dict) -> dict:
    errors = validate(policy)
    if errors:
        raise ValueError("; ".join(errors))
    policy["hash"] = _hash(policy)
    p = Path(data_dir) / "policy.json"
    p.write_text(json.dumps(policy, ensure_ascii=False, indent=2), encoding="utf-8")
    return policy


def ensure_policy(data_dir) -> dict:
    p = Path(data_dir) / "policy.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return apply_preset(data_dir, "balanced")


def apply_preset(data_dir, name: str) -> dict:
    src = PRESETS_DIR / f"policy.{name}.json"
    if not src.exists():
        raise ValueError(f"unknown preset {name}")
    policy = json.loads(src.read_text(encoding="utf-8"))
    current = Path(data_dir) / "policy.json"
    version = 1
    if current.exists():
        version = json.loads(current.read_text(encoding="utf-8")).get("version", 0) + 1
    policy["version"] = version
    return save(data_dir, policy)


def patch_policy(data_dir, patch: dict) -> dict:
    policy = copy.deepcopy(load(data_dir))
    for k, v in patch.items():
        if k == "classes" and isinstance(v, dict):
            for cname, cparams in v.items():
                policy.setdefault("classes", {}).setdefault(cname, {}).update(cparams)
        else:
            policy[k] = v
    policy["version"] = policy.get("version", 0) + 1
    return save(data_dir, policy)
