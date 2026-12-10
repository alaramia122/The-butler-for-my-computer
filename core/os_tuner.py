"""os-tuner — LLM picks from the allowlist catalog, deterministic code applies.

User-level items: winreg readers/apply/rollback with before/after snapshots.
Admin items: level 0 generates commented .ps1 + rollback for the USER to run;
levels 1-2 go through the admin-helper (allowlist pipe, standing permissions).
No arbitrary registry keys or commands — ever.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

CATALOG = [
    {"id": "known_folder.Downloads", "title": "Redirect Downloads", "scope": "user",
     "risk": "medium", "reg_value": "{374DE290-123F-4565-9164-39C4925E467B}",
     "mechanism": "HKCU User Shell Folders + move contents + explorer restart",
     "note": "Проверить конфликт с OneDrive Known Folder Move"},
    {"id": "known_folder.Documents", "title": "Redirect Documents", "scope": "user",
     "risk": "medium", "reg_value": "Personal",
     "mechanism": "HKCU User Shell Folders + move contents"},
    {"id": "known_folder.Desktop", "title": "Redirect Desktop", "scope": "user",
     "risk": "medium", "reg_value": "Desktop",
     "mechanism": "HKCU User Shell Folders + move contents"},
    {"id": "known_folder.Pictures", "title": "Redirect Pictures", "scope": "user",
     "risk": "medium", "reg_value": "My Pictures",
     "mechanism": "HKCU User Shell Folders + move contents"},
    {"id": "known_folder.Music", "title": "Redirect Music", "scope": "user",
     "risk": "medium", "reg_value": "My Music",
     "mechanism": "HKCU User Shell Folders + move contents"},
    {"id": "known_folder.Videos", "title": "Redirect Videos", "scope": "user",
     "risk": "medium", "reg_value": "My Video",
     "mechanism": "HKCU User Shell Folders + move contents"},
    {"id": "browser.download_dir", "title": "Browser download folder (Chrome/Edge)",
     "scope": "user", "risk": "low",
     "mechanism": "HKCU\\Software\\Policies\\{Google\\Chrome,Microsoft\\Edge}\\DownloadDirectory"},
    {"id": "storage_sense", "title": "Storage Sense (без очистки Downloads)",
     "scope": "user", "risk": "low",
     "mechanism": "HKCU\\...\\StorageSense\\Parameters\\StoragePolicy"},
    {"id": "temp.redirect", "title": "Redirect user TEMP/TMP", "scope": "user",
     "risk": "high", "mechanism": "HKCU\\Environment",
     "note": "По умолчанию не предлагается: капризные установщики"},
    {"id": "hibernation.off", "title": "Disable hibernation (frees hiberfil.sys ≈ RAM)",
     "scope": "admin", "risk": "medium", "mechanism": "powercfg /h off",
     "rollback": "powercfg /h on"},
    {"id": "pagefile.move", "title": "Pagefile placement", "scope": "admin",
     "risk": "high", "mechanism": "Win32_PageFileSetting + reboot",
     "note": "BSOD dumps need a pagefile on C:"},
    {"id": "dism.component_cleanup", "title": "Windows component cleanup",
     "scope": "admin", "risk": "low",
     "mechanism": "DISM /Online /Cleanup-Image /StartComponentCleanup"},
    {"id": "delivery_optimization.cache", "title": "Delivery Optimization cache",
     "scope": "admin", "risk": "low", "mechanism": "Delete-DeliveryOptimizationCache"},
    {"id": "long_paths.enable", "title": "Enable long paths > 260", "scope": "admin",
     "risk": "low", "mechanism": "HKLM FileSystem\\LongPathsEnabled=1", "rollback": "=0"},
]

USF_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
SAFE_TARGET = re.compile(r"^[A-Za-z]:\\[^\x00-\x1f\"';|&<>]*$")


class AdminRequired(Exception):
    def __init__(self, script_path, rollback_path):
        super().__init__("admin item: run the generated script elevated")
        self.script_path = script_path
        self.rollback_path = rollback_path


def describe(item_id):
    return next((i for i in CATALOG if i["id"] == item_id), None)


def list_items(scope=None):
    return [i for i in CATALOG if scope is None or i["scope"] == scope]


def _require_windows():
    if sys.platform != "win32":
        raise RuntimeError("os-tuner applies on Windows only (readers/apply)")


def _reg_get(hive, key, value):
    import winreg
    with winreg.OpenKey(hive, key, 0, winreg.KEY_READ) as k:
        try:
            data, _ = winreg.QueryValueEx(k, value)
            return data
        except FileNotFoundError:
            return None


def _reg_set(hive, key, value, data, kind=None):
    import winreg
    with winreg.CreateKeyEx(hive, key, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, value, 0, kind or winreg.REG_SZ, data)


def read_current(item_id):
    """Deterministic current-value reader (also used to verify admin results)."""
    item = describe(item_id)
    if item is None:
        raise ValueError(f"not in allowlist: {item_id}")
    if sys.platform != "win32":
        return None
    import winreg
    if item_id.startswith("known_folder."):
        raw = _reg_get(winreg.HKEY_CURRENT_USER, USF_KEY, item["reg_value"])
        return os.path.expandvars(raw) if raw else None
    if item_id == "browser.download_dir":
        out = {}
        for browser, key in (("chrome", r"Software\Policies\Google\Chrome"),
                             ("edge", r"Software\Policies\Microsoft\Edge")):
            out[browser] = _reg_get(winreg.HKEY_CURRENT_USER, key, "DownloadDirectory")
        return out
    if item_id == "storage_sense":
        key = r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy"
        out = {}
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                for name in ("01", "04", "08", "32"):
                    out[name] = _reg_get(winreg.HKEY_CURRENT_USER, key, name)
        except FileNotFoundError:
            pass
        return out
    if item_id == "temp.redirect":
        return {"TEMP": _reg_get(winreg.HKEY_CURRENT_USER, "Environment", "TEMP"),
                "TMP": _reg_get(winreg.HKEY_CURRENT_USER, "Environment", "TMP")}
    if item_id == "hibernation.off":
        p = r"C:\hiberfil.sys"
        return {"present": os.path.exists(p),
                "bytes": os.path.getsize(p) if os.path.exists(p) else 0}
    if item_id == "long_paths.enable":
        return _reg_get(winreg.HKEY_LOCAL_MACHINE,
                        r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled")
    if item_id == "pagefile.move":
        return _reg_get(winreg.HKEY_LOCAL_MACHINE,
                        r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management",
                        "PagingFiles")
    return None


def onedrive_kfm_conflict(item_id) -> bool:
    """Known Folder Move intercepts redirection — detect before proposing."""
    if not item_id.startswith("known_folder."):
        return False
    cur = read_current(item_id)
    return bool(cur and "onedrive" in str(cur).casefold())


def _snapshot(conn, item_id, before):
    conn.execute(
        """INSERT INTO settings(item_id,scope,before_json,applied_at)
           VALUES(?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET
           before_json=excluded.before_json, applied_at=excluded.applied_at""",
        (item_id, describe(item_id)["scope"], json.dumps(before, ensure_ascii=False),
         time.time()))
    conn.commit()


def _finish(conn, item_id, after):
    conn.execute("UPDATE settings SET after_json=? WHERE item_id=?",
                 (json.dumps(after, ensure_ascii=False), item_id))
    conn.commit()


def apply(conn, item_id: str, target, data_dir, admin_level=0, executor=None) -> dict:
    """Apply a catalog item. User items: code + snapshot. Admin: script/helper."""
    item = describe(item_id)
    if item is None:
        raise ValueError(f"not in allowlist: {item_id}")
    if item["scope"] == "admin":
        if admin_level >= 1:
            from admin_helper import client
            return client.request(item_id, target)
        raise AdminRequired(*render_admin_script(item_id, target, data_dir))
    _require_windows()
    import winreg
    if isinstance(target, str) and not SAFE_TARGET.match(target):
        raise ValueError("unsafe target path")
    before = read_current(item_id)

    if item_id.startswith("known_folder."):
        if onedrive_kfm_conflict(item_id):
            raise RuntimeError("OneDrive Known Folder Move активен для этой папки — "
                               "сначала отключите KFM в настройках OneDrive")
        _snapshot(conn, item_id, before)
        os.makedirs(target, exist_ok=True)
        _reg_set(winreg.HKEY_CURRENT_USER, USF_KEY, item["reg_value"], target,
                 winreg.REG_EXPAND_SZ)
        moved = 0
        if before and os.path.isdir(before) and executor is not None:
            ops = []
            for i, name in enumerate(sorted(os.listdir(before))):
                src = os.path.join(before, name)
                ops.append({"op_id": f"kf{i}", "kind": "move", "src": src,
                            "dst": os.path.join(target, name),
                            "size": os.path.getsize(src) if os.path.isfile(src) else 0})
            if ops:
                rep = executor.execute(f"redirect-{item_id}", ops, approved=True)
                moved = rep["done"]
        _finish(conn, item_id, {"path": target, "moved": moved})
        return {"ok": True, "moved": moved,
                "note": "перезапустите Explorer (или перезайдите), чтобы изменения "
                        "подхватились всеми приложениями"}

    if item_id == "browser.download_dir":
        _snapshot(conn, item_id, before)
        for key in (r"Software\Policies\Google\Chrome",
                    r"Software\Policies\Microsoft\Edge"):
            _reg_set(winreg.HKEY_CURRENT_USER, key, "DownloadDirectory", target)
        _finish(conn, item_id, {"path": target})
        return {"ok": True}

    if item_id == "storage_sense":
        _snapshot(conn, item_id, before)
        key = r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy"
        retention = int(target.get("retention_days", 30)) if isinstance(target, dict) else 30
        bin_days = min((d for d in (1, 14, 30, 60) if d >= retention), default=60)
        _reg_set(winreg.HKEY_CURRENT_USER, key, "01", 1, winreg.REG_DWORD)
        _reg_set(winreg.HKEY_CURRENT_USER, key, "04", bin_days, winreg.REG_DWORD)
        _reg_set(winreg.HKEY_CURRENT_USER, key, "08", 1, winreg.REG_DWORD)
        _reg_set(winreg.HKEY_CURRENT_USER, key, "32", 0, winreg.REG_DWORD)  # never Downloads
        _finish(conn, item_id, {"enabled": True, "bin_days": bin_days, "downloads": "never"})
        return {"ok": True}

    if item_id == "temp.redirect":
        _snapshot(conn, item_id, before)
        for v in ("TEMP", "TMP"):
            _reg_set(winreg.HKEY_CURRENT_USER, "Environment", v, target,
                     winreg.REG_EXPAND_SZ)
        _finish(conn, item_id, {"path": target})
        return {"ok": True, "note": "нужен перезход в систему"}

    raise ValueError(f"no user-level apply for {item_id}")


def rollback(conn, item_id: str, data_dir, admin_level=0) -> dict:
    row = conn.execute("SELECT before_json FROM settings WHERE item_id=?",
                       (item_id,)).fetchone()
    if row is None or row["before_json"] is None:
        return {"ok": False, "message": "нет снимка для отката"}
    before = json.loads(row["before_json"])
    item = describe(item_id)
    if item["scope"] == "admin":
        if admin_level >= 1:
            from admin_helper import client
            return client.request(item_id, before, rollback=True)
        raise AdminRequired(*render_admin_script(item_id, before, data_dir, rollback=True))
    _require_windows()
    import winreg
    if item_id.startswith("known_folder."):
        if before:
            _reg_set(winreg.HKEY_CURRENT_USER, USF_KEY, item["reg_value"], before,
                     winreg.REG_EXPAND_SZ)
    elif item_id == "browser.download_dir":
        for browser, key in (("chrome", r"Software\Policies\Google\Chrome"),
                             ("edge", r"Software\Policies\Microsoft\Edge")):
            val = (before or {}).get(browser)
            if val:
                _reg_set(winreg.HKEY_CURRENT_USER, key, "DownloadDirectory", val)
    elif item_id == "temp.redirect":
        for v in ("TEMP", "TMP"):
            if (before or {}).get(v):
                _reg_set(winreg.HKEY_CURRENT_USER, "Environment", v, before[v],
                         winreg.REG_EXPAND_SZ)
    conn.execute("UPDATE settings SET after_json=NULL WHERE item_id=?", (item_id,))
    conn.commit()
    return {"ok": True, "restored": before}


ADMIN_SCRIPTS = {
    "hibernation.off": (
        "# Отключает гибернацию и удаляет hiberfil.sys (освобождает ~объём RAM на C:).\n"
        "# Откат: powercfg /h on\n"
        "powercfg /h off\n",
        "powercfg /h on\n"),
    "dism.component_cleanup": (
        "# Штатная очистка хранилища компонентов Windows (WinSxS). Безопасно, долго.\n"
        "DISM /Online /Cleanup-Image /StartComponentCleanup\n",
        "# Откат не требуется: штатная операция обслуживания.\n"),
    "delivery_optimization.cache": (
        "# Очищает кэш Delivery Optimization (обновления Windows).\n"
        "Delete-DeliveryOptimizationCache -Force\n",
        "# Откат не требуется: кэш наполнится заново.\n"),
    "long_paths.enable": (
        "# Включает поддержку путей > 260 символов.\n"
        "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\FileSystem' "
        "-Name LongPathsEnabled -Value 1 -Type DWord\n",
        "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\FileSystem' "
        "-Name LongPathsEnabled -Value 0 -Type DWord\n"),
    "pagefile.move": (
        "# ВНИМАНИЕ: перенос файла подкачки. Для дампов BSOD оставьте pagefile на C:.\n"
        "# Целевой том: {target}\n"
        "$cs = Get-CimInstance Win32_ComputerSystem\n"
        "if ($cs.AutomaticManagedPagefile) {{ Set-CimInstance $cs -Property @{{AutomaticManagedPagefile=$false}} }}\n"
        "Get-CimInstance Win32_PageFileSetting | Remove-CimInstance\n"
        "New-CimInstance -ClassName Win32_PageFileSetting -Property @{{Name='{target}\\pagefile.sys'; InitialSize=0; MaximumSize=0}}\n"
        "# Требуется перезагрузка.\n",
        "# Откат: вернуть автоматическое управление файлом подкачки.\n"
        "$cs = Get-CimInstance Win32_ComputerSystem\n"
        "Set-CimInstance $cs -Property @{{AutomaticManagedPagefile=$true}}\n"
        "# Требуется перезагрузка.\n"),
}


def render_admin_script(item_id, target, data_dir, rollback=False):
    """Level 0: commented .ps1 for the user + rollback script. Returns paths."""
    item = describe(item_id)
    if item is None or item["scope"] != "admin":
        raise ValueError(f"not an admin catalog item: {item_id}")
    body, rb = ADMIN_SCRIPTS.get(item_id, ("# STUB: manual step\n", "# n/a\n"))
    if isinstance(target, str):
        if not SAFE_TARGET.match(target) and target:
            raise ValueError("unsafe target")
        body = body.replace("{target}", target.rstrip("\\"))
    scripts = Path(data_dir) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    suffix = ".rollback.ps1" if rollback else ".ps1"
    name = item_id.replace(".", "_") + suffix
    path = scripts / name
    header = (f"# fs-butler admin script: {item['title']}\n"
              f"# Запустите в PowerShell ОТ АДМИНИСТРОРА. Агент права не повышает.\n"
              f"# Механизм: {item['mechanism']}\n")
    path.write_text(header + (rb if rollback else body), encoding="utf-8-sig")
    rb_path = scripts / (item_id.replace(".", "_") + ".rollback.ps1")
    if not rollback:
        rb_path.write_text(header + rb, encoding="utf-8-sig")
    return str(path), str(rb_path)
