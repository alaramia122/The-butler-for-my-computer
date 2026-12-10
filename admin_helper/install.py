"""One-time elevated install/uninstall scripts for the admin-helper.

The USER runs install_helper.ps1 elevated (level 0 -> 1 transition). It creates
a SYSTEM scheduled task (onstart) running service.py; the pipe ACL is bound to
the installing user's SID. Standing permissions are granted later per item via
`hermes fs-butler admin-grant <item>` (user consent, recorded, revocable).
"""

from __future__ import annotations

from pathlib import Path

INSTALL_PS1 = r"""# fs-butler admin-helper install (run elevated, ONCE, by the user)
# Creates a SYSTEM scheduled task; the agent itself never elevates.
$ErrorActionPreference = 'Stop'
$pluginDir = '{plugin_dir}'
$python = '{python}'
$perms = '{permissions}'
$auditDir = 'C:\ProgramData\fs-butler'
New-Item -ItemType Directory -Force -Path $auditDir | Out-Null
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$audit = Join-Path $auditDir 'audit.jsonl'
$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + $pluginDir + '\admin_helper\service.py" --permissions "' + $perms + '" --user-sid ' + $sid + ' --audit "' + $audit + '"')
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
Register-ScheduledTask -TaskName 'fs-butler-admin' -Action $action -Trigger $trigger -Principal $principal -Force
Start-ScheduledTask -TaskName 'fs-butler-admin'
Write-Host 'fs-butler admin-helper installed. Grant per-item permissions: hermes fs-butler admin-grant <item>'
"""

UNINSTALL_PS1 = r"""# fs-butler admin-helper uninstall (run elevated)
Stop-ScheduledTask -TaskName 'fs-butler-admin' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'fs-butler-admin' -Confirm:$false
Remove-Item -Recurse -Force 'C:\ProgramData\fs-butler' -ErrorAction SilentlyContinue
Write-Host 'fs-butler admin-helper removed.'
"""


def render_install(plugin_dir: str, python: str, data_dir: str) -> tuple[str, str]:
    """Write install/uninstall scripts; return their paths."""
    scripts = Path(data_dir) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    perms = str(Path(data_dir) / "admin_permissions.json")
    if not Path(perms).exists():
        Path(perms).write_text("{}", encoding="utf-8")
    inst = scripts / "install_helper.ps1"
    inst.write_text(INSTALL_PS1.format(plugin_dir=plugin_dir, python=python,
                                       permissions=perms), encoding="utf-8-sig")
    un = scripts / "uninstall_helper.ps1"
    un.write_text(UNINSTALL_PS1, encoding="utf-8-sig")
    return str(inst), str(un)
