"""Windows Task Scheduler installer/uninstaller (works for both .exe and pythonw.exe)."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from . import __task_name__


def is_windows() -> bool:
    return os.name == "nt"


def is_admin() -> bool:
    if not is_windows():
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_current_windows_user() -> str:
    domain = os.environ.get("USERDOMAIN", "")
    user = os.environ.get("USERNAME", "")
    return f"{domain}\\{user}" if domain else user


def resolve_task_command() -> tuple[str, str, str]:
    """Return (executable, arguments, working_dir) for the scheduled task."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), "wake", str(exe.parent)

    # Running from Python source: prefer pythonw.exe so no console flashes
    py = Path(sys.executable).resolve()
    pythonw = py.parent / "pythonw.exe"
    if not pythonw.exists():
        found = shutil.which("pythonw.exe")
        pythonw = Path(found) if found else py

    # Locate run.py at repo root if present, otherwise invoke -m tvwake
    pkg_dir = Path(__file__).resolve().parent
    repo_root = pkg_dir.parent.parent
    run_py = repo_root / "run.py"
    if run_py.exists():
        return str(pythonw), f'"{run_py}" wake', str(repo_root)
    return str(pythonw), "-m tvwake wake", str(Path.cwd())


def build_task_xml(
    command: str,
    arguments: str,
    working_dir: str,
    user_id: str,
    *,
    boot: bool = False,
    logon: bool = True,
    sleep_resume: bool = True,
) -> str:
    """Build a Windows Task Scheduler 1.4 XML definition."""
    triggers: list[str] = []
    if boot:
        triggers.append(
            """    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>PT3S</Delay>
    </BootTrigger>"""
        )
    if logon:
        triggers.append(
            f"""    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user_id)}</UserId>
    </LogonTrigger>"""
        )
    if sleep_resume:
        triggers.append(
            """    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] and EventID=507]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>"""
        )

    if not triggers:
        raise ValueError("Select at least one trigger (boot, logon, or sleep_resume).")

    # S4U allows BootTrigger to fire before interactive user logon without storing a password
    logon_type = "S4U" if boot else "InteractiveToken"
    triggers_xml = "\n".join(triggers)

    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>TV Wake on PC: Wakes your Smart TV over LAN/Wi-Fi when Windows boots, logs in, or resumes from sleep.</Description>
  </RegistrationInfo>
  <Triggers>
{triggers_xml}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user_id)}</UserId>
      <LogonType>{logon_type}</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT2M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(working_dir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if is_windows() else 0


def get_task_status(task_name: str = __task_name__) -> dict[str, str | bool]:
    """Query whether the scheduled task is installed and its basic status."""
    if not is_windows():
        return {"installed": False, "summary": "Windows Task Scheduler only"}
    res = subprocess.run(
        ["schtasks.exe", "/Query", "/TN", task_name, "/V", "/FO", "LIST"],
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=_no_window(),
    )
    if res.returncode != 0:
        return {"installed": False, "summary": "Not installed"}

    has_boot = "At system start" in res.stdout or "Sistem ba" in res.stdout
    return {
        "installed": True,
        "has_boot": has_boot,
        "summary": "Installed (Boot + Logon + Sleep Wake)" if has_boot else "Installed (Logon + Sleep Wake)",
    }


def install_task(
    *,
    boot: bool = False,
    logon: bool = True,
    sleep_resume: bool = True,
    task_name: str = __task_name__,
    elevate_if_needed: bool = False,
) -> tuple[bool, str]:
    """Create or update the Windows Scheduled Task."""
    if not is_windows():
        return False, "Automatic task installation is only supported on Windows."

    cmd, args, cwd = resolve_task_command()
    user_id = get_current_windows_user()
    xml_content = build_task_xml(
        cmd,
        args,
        cwd,
        user_id,
        boot=boot,
        logon=logon,
        sleep_resume=sleep_resume,
    )

    tmp_path = Path(tempfile.gettempdir()) / f"{task_name}.xml"
    tmp_path.write_text(xml_content, encoding="utf-16")

    try:
        if boot and not is_admin():
            if not elevate_if_needed:
                return (
                    False,
                    "Pre-login Boot trigger requires Administrator privileges. "
                    "Re-run as Admin or disable 'Pre-login Boot'.",
                )
            # Launch elevated schtasks.exe via UAC ShellExecuteW
            params = f'/Create /TN "{task_name}" /XML "{tmp_path}" /F'
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "schtasks.exe", params, None, 0)
            if rc <= 32:
                return False, "Administrator UAC prompt was cancelled or failed."
            # Give schtasks a moment to finish registration
            import time

            for _ in range(15):
                time.sleep(0.3)
                st = get_task_status(task_name)
                if st.get("installed") and st.get("has_boot"):
                    return True, f"Installed task '{task_name}' with Pre-Login Boot + Logon + Sleep triggers."
            return True, f"Requested elevated task installation for '{task_name}'."

        res = subprocess.run(
            ["schtasks.exe", "/Create", "/TN", task_name, "/XML", str(tmp_path), "/F"],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=_no_window(),
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout).strip()
            return False, f"schtasks failed: {err}"

        parts = []
        if boot:
            parts.append("System Boot (+3s)")
        if logon:
            parts.append("User Logon")
        if sleep_resume:
            parts.append("Sleep/Hibernate Resume")
        return True, f"Installed '{task_name}' ({', '.join(parts)})."
    finally:
        # Delay cleanup slightly if elevated UAC process is reading the XML
        if not (boot and not is_admin() and elevate_if_needed):
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def uninstall_task(task_name: str = __task_name__, elevate_if_needed: bool = False) -> tuple[bool, str]:
    """Remove the Windows Scheduled Task."""
    if not is_windows():
        return False, "Windows Task Scheduler only."

    res = subprocess.run(
        ["schtasks.exe", "/Delete", "/TN", task_name, "/F"],
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=_no_window(),
    )
    if res.returncode == 0:
        return True, f"Removed scheduled task '{task_name}'."

    if elevate_if_needed and not is_admin():
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "schtasks.exe", f'/Delete /TN "{task_name}" /F', None, 0)
        if rc > 32:
            return True, f"Requested elevated removal of '{task_name}'."

    err = (res.stderr or res.stdout).strip()
    return False, f"Could not remove '{task_name}': {err}"
