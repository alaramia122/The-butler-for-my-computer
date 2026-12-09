"""os-tuner catalog (§13) — LLM picks from allowlist, code applies.

Phase 0: catalog data + structure. Readers/apply/rollback for Windows items
are implemented in the integration phase on the target machine.
Admin ladder (§13.3): level 0 manual .ps1 (default) -> level 1 helper service
(named pipe, allowlist only) -> level 2 autonomy. Helper lives in admin_helper/.
"""

from __future__ import annotations

CATALOG = [
    {"id": "known_folder.Downloads", "title": "Redirect Downloads",
     "scope": "user", "risk": "medium",
     "mechanism": "SHSetKnownFolderPath / HKCU User Shell Folders + executor move + explorer restart",
     "rollback": "restore previous known-folder path + move back",
     "note": "Проверить конфликт с OneDrive Known Folder Move"},
    {"id": "known_folder.Documents", "title": "Redirect Documents", "scope": "user",
     "risk": "medium", "mechanism": "same as Downloads", "rollback": "same"},
    {"id": "known_folder.Desktop", "title": "Redirect Desktop", "scope": "user",
     "risk": "medium", "mechanism": "same", "rollback": "same"},
    {"id": "browser.download_dir", "title": "Browser download folder (Chrome/Edge)",
     "scope": "user", "risk": "low",
     "mechanism": "HKCU\\Software\\Policies\\...\\DownloadDirectory", "rollback": "delete policy value"},
    {"id": "storage_sense", "title": "Storage Sense config", "scope": "user", "risk": "low",
     "mechanism": "HKCU\\...\\StorageSense\\Parameters\\StoragePolicy; запрет очистки Downloads",
     "rollback": "restore snapshot"},
    {"id": "hibernation.off", "title": "Disable hibernation (frees hiberfil.sys ≈ RAM)",
     "scope": "admin", "risk": "medium", "mechanism": "powercfg /h off",
     "rollback": "powercfg /h on"},
    {"id": "pagefile.move", "title": "Pagefile placement", "scope": "admin", "risk": "high",
     "mechanism": "HKLM Memory Management\\PagingFiles + reboot",
     "rollback": "restore + reboot", "note": "BSOD dumps need pagefile on C:"},
    {"id": "dism.component_cleanup", "title": "Windows component cleanup", "scope": "admin",
     "risk": "low", "mechanism": "DISM /Online /Cleanup-Image /StartComponentCleanup",
     "rollback": "n/a (штатная операция)"},
    {"id": "delivery_optimization.cache", "title": "Delivery Optimization cache",
     "scope": "admin", "risk": "low", "mechanism": "штатная очистка/лимит", "rollback": "n/a"},
    {"id": "long_paths.enable", "title": "Enable long paths > 260", "scope": "admin",
     "risk": "low", "mechanism": "HKLM FileSystem\\LongPathsEnabled=1", "rollback": "=0"},
    {"id": "temp.redirect", "title": "Redirect user TEMP/TMP", "scope": "user",
     "risk": "high", "mechanism": "HKCU\\Environment", "rollback": "restore",
     "note": "По умолчанию выключен: капризные установщики"},
]


def list_items(scope=None):
    return [i for i in CATALOG if scope is None or i["scope"] == scope]


def describe(item_id):
    for i in CATALOG:
        if i["id"] == item_id:
            return i
    return None


def read_current(item_id):
    raise NotImplementedError("STUB(integration): Windows reader on target machine")


def apply(item_id, target, admin_level=0):
    raise NotImplementedError("STUB(integration): apply via catalog code; admin items -> .ps1")


def render_admin_script(item_id, target) -> str:
    """Level 0: commented .ps1 for the user to run elevated (+ rollback)."""
    item = describe(item_id)
    if item is None:
        raise ValueError(item_id)
    return (f"# fs-butler admin script: {item['title']}\n"
            f"# Mechanism: {item['mechanism']}\n"
            f"# Rollback: {item['rollback']}\n"
            f"# Target: {target}\n"
            "# STUB: filled by integration phase\n")
