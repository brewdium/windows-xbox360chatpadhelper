"""Install / uninstall the background service (needs administrator rights; elevates itself via UAC).

install:
  1. copy chatpad360.exe + chatpad360w.exe to C:\\Program Files\\Chatpad360 (exe build only)
  2. C:\\ProgramData\\Chatpad360\\keymap.json (kept if it already exists; editable by all users)
  3. install the ViGEm Bus driver if missing (bundled installer) - needed for the virtual gamepad
  4. switch connected controllers to WinUSB
  5. scheduled task "Chatpad360": runs `chatpad360w.exe service` as SYSTEM at boot
  6. tray icon for every user at sign-in (HKLM Run key), and start it now for you
  7. allow services to send Ctrl+Alt+Del (SoftwareSASGeneration policy) for the mouse-mode Start button
uninstall reverses all of it and puts the controllers back on Microsoft's driver.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import control, winusb
from .paths import (CONSOLE_EXE, DATA_DIR, DEFAULT_KEYMAP, FROZEN, INSTALL_DIR, INSTALLED_KEYMAP, LOG_DIR,
                    WINDOWED_EXE, self_command, source_root)

TASK_NAME = "Chatpad360"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Chatpad360 Tray"
NO_WINDOW = 0x08000000
# Ctrl+Alt+Del from software (SendSAS) needs this policy: 1 = services, 2 = ease-of-access apps, 3 = both.
SAS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
SAS_VALUE = "SoftwareSASGeneration"
OUR_KEY = r"SOFTWARE\Chatpad360"     # remembers the policy's previous value so uninstall can restore it


def say(*a):
    print(*a, flush=True)


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_elevated(args):
    """Re-run this program elevated (UAC prompt) in a new console and wait for it. Returns its exit code."""
    import win32con
    import win32event
    import win32process
    from win32com.shell import shell, shellcon
    cmd = self_command(False, *args, "--pause")
    params = subprocess.list2cmdline(cmd[1:])
    info = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile=cmd[0],
                                lpParameters=params, lpDirectory=os.getcwd(), nShow=win32con.SW_SHOWNORMAL)
    h = info["hProcess"]
    win32event.WaitForSingleObject(h, win32event.INFINITE)
    return win32process.GetExitCodeProcess(h)


def _run(cmd, check=False):
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {(r.stderr or r.stdout).strip()}")
    return r


def is_installed():
    return _run(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0


def installed_command(windowed, *args):
    """Command line of the installed copy (exe build) or of this source checkout."""
    if FROZEN:
        return [os.path.join(INSTALL_DIR, WINDOWED_EXE if windowed else CONSOLE_EXE), *args]
    return self_command(windowed, *args)


def _working_dir():
    return INSTALL_DIR if FROZEN else source_root()


# ----------------------------------------------------------------------------- steps

def _kill(pattern):
    """Kill chatpad360 processes (exe build or pythonw from source) whose command line matches pattern."""
    _run(["powershell", "-NoProfile", "-Command",
          "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq '" + WINDOWED_EXE + "' -or "
          "($_.Name -eq 'pythonw.exe' -and $_.CommandLine -match 'chatpad360')) -and $_.CommandLine -match '"
          + pattern + "' -and $_.ProcessId -ne " + str(os.getpid()) + " } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"])


def stop_service():
    _run(["schtasks", "/End", "/TN", TASK_NAME])
    _kill(r"\b(service|worker)\b")
    time.sleep(1)


def start_service():
    return _run(["schtasks", "/Run", "/TN", TASK_NAME])


def _stop_everything():
    """Stop the task, its worker, and any tray icons, so files can be replaced/removed."""
    stop_service()
    _kill(r"\btray\b")
    time.sleep(1)


def _copy_program():
    if not FROZEN:
        say("  - running from source: the service will run this checkout with Python")
        return
    here = os.path.dirname(sys.executable)
    if os.path.normcase(here) == os.path.normcase(INSTALL_DIR):
        say("  - already running from", INSTALL_DIR)
        return
    os.makedirs(INSTALL_DIR, exist_ok=True)
    for name in (CONSOLE_EXE, WINDOWED_EXE):
        src = os.path.join(here, name)
        if not os.path.exists(src):
            raise RuntimeError(f"{name} must be next to {os.path.basename(sys.executable)}")
        shutil.copy2(src, os.path.join(INSTALL_DIR, name))
    for extra in ("README.md", "LICENSE"):
        if os.path.exists(os.path.join(here, extra)):
            shutil.copy2(os.path.join(here, extra), os.path.join(INSTALL_DIR, extra))
    say("  - program copied to", INSTALL_DIR)


def _setup_data():
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists(INSTALLED_KEYMAP):
        say("  - keeping your existing keymap", INSTALLED_KEYMAP)
    else:
        shutil.copy2(DEFAULT_KEYMAP, INSTALLED_KEYMAP)
        say("  - keymap:", INSTALLED_KEYMAP)
    # Let normal users edit the keymap (S-1-5-32-545 = BUILTIN\Users, M = modify).
    _run(["icacls", INSTALLED_KEYMAP, "/grant", "*S-1-5-32-545:M"])


def vigem_installed():
    return _run(["sc", "query", "ViGEmBus"]).returncode == 0


def _bundled_vigem_msi():
    import vgamepad
    arch = "x64" if sys.maxsize > 2**32 else "x86"
    return os.path.join(os.path.dirname(vgamepad.__file__), "win", "vigem", "install", arch, f"ViGEmBusSetup_{arch}.msi")


def _ensure_vigem():
    if vigem_installed():
        say("  - ViGEm Bus driver: already installed")
        return
    msi = _bundled_vigem_msi()
    if not os.path.exists(msi):
        say("  ! ViGEm Bus driver missing and no bundled installer found - the virtual gamepad won't work.")
        say("    Get it from https://github.com/nefarius/ViGEmBus/releases")
        return
    say("  - installing the ViGEm Bus driver (virtual gamepad support)...")
    tmp = os.path.join(tempfile.gettempdir(), "ViGEmBusSetup.msi")
    shutil.copy2(msi, tmp)  # msiexec can't read from inside the exe's temporary folder reliably
    r = _run(["msiexec", "/i", tmp, "/passive", "/norestart"])
    say("    done" if r.returncode in (0, 3010) else f"    ! msiexec returned {r.returncode}")


def _swap_drivers():
    ids = winusb.find_controllers()
    if not ids:
        say("  - no wired Xbox 360 controller connected right now.")
        say("    That's fine: the service switches it to WinUSB automatically when you plug it in.")
        return
    for iid in ids:
        say(f"  - {iid}: {winusb.install_winusb(iid)}")


def _task_xml():
    cmd = installed_command(True, "service")
    exe, args = cmd[0], subprocess.list2cmdline(cmd[1:])
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Xbox 360 Chatpad helper: keeps the chatpad/gamepad driver running (works on the sign-in screen too).</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>{esc(exe)}</Command><Arguments>{esc(args)}</Arguments><WorkingDirectory>{esc(_working_dir())}</WorkingDirectory></Exec></Actions>
</Task>"""


def _register_task():
    path = os.path.join(tempfile.gettempdir(), "chatpad360-task.xml")
    with open(path, "w", encoding="utf-16") as f:
        f.write(_task_xml())
    try:
        _run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", path, "/F"], check=True)
    finally:
        os.remove(path)
    _run(["schtasks", "/Run", "/TN", TASK_NAME], check=True)
    say(f"  - background task '{TASK_NAME}' registered (starts at boot, runs as SYSTEM) and started")


def _register_tray():
    import winreg
    cmd = subprocess.list2cmdline(installed_command(True, "tray"))
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
        winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, cmd)
    say("  - tray icon starts automatically when anyone signs in")


def _console_user():
    """DOMAIN\\user signed in on the screen, or None."""
    try:
        import win32ts
        sid = win32ts.WTSGetActiveConsoleSessionId()
        user = win32ts.WTSQuerySessionInformation(None, sid, win32ts.WTSUserName)
        dom = win32ts.WTSQuerySessionInformation(None, sid, win32ts.WTSDomainName)
        return f"{dom}\\{user}" if user else None
    except Exception:
        return None


def _start_tray_for_user():
    """Start the tray as the signed-in user, *not* elevated (we are elevated here)."""
    user = _console_user()
    if not user:
        return
    cmd = installed_command(True, "tray")
    name = "Chatpad360-tray-once"
    tr = subprocess.list2cmdline(cmd)
    r = _run(["schtasks", "/Create", "/TN", name, "/TR", tr, "/SC", "ONCE", "/ST", "00:00", "/RU", user, "/IT", "/RL", "LIMITED", "/F"])
    if r.returncode == 0:
        _run(["schtasks", "/Run", "/TN", name])
        time.sleep(2)
        say("  - tray icon started")
    _run(["schtasks", "/Delete", "/TN", name, "/F"])


def _reg(key, access):
    import winreg
    return winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, key, 0, access | winreg.KEY_WOW64_64KEY)


def _allow_sas():
    import winreg
    with _reg(SAS_KEY, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        try:
            old = winreg.QueryValueEx(k, SAS_VALUE)[0]
        except OSError:
            old = None
        if old in (1, 3):
            return
        winreg.SetValueEx(k, SAS_VALUE, 0, winreg.REG_DWORD, 3 if old == 2 else 1)
    with _reg(OUR_KEY, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "PreviousSoftwareSASGeneration", 0, winreg.REG_SZ, "" if old is None else str(old))
    say("  - allowed Ctrl+Alt+Del from the background service (mouse mode: Start button)")


def _restore_sas():
    import winreg
    try:
        # OpenKey, not CreateKeyEx: just looking must not leave an empty HKLM\SOFTWARE\Chatpad360 behind.
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OUR_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            old = winreg.QueryValueEx(k, "PreviousSoftwareSASGeneration")[0]
    except OSError:
        return                       # we never changed it
    with _reg(SAS_KEY, winreg.KEY_SET_VALUE) as k:
        if old == "":
            try:
                winreg.DeleteValue(k, SAS_VALUE)
            except OSError:
                pass
        else:
            winreg.SetValueEx(k, SAS_VALUE, 0, winreg.REG_DWORD, int(old))
    try:
        winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, OUR_KEY, winreg.KEY_WOW64_64KEY, 0)
    except OSError:
        pass
    say("  - Ctrl+Alt+Del policy restored")


def install():
    say("Installing the Xbox 360 Chatpad helper\n")
    _stop_everything()
    _copy_program()
    _setup_data()
    _ensure_vigem()
    _swap_drivers()
    _register_task()
    _register_tray()
    _allow_sas()
    _start_tray_for_user()
    for _ in range(20):
        reply = control.request("status")
        if reply:
            say(f"\nService is running: {reply['status']}")
            break
        time.sleep(0.5)
    else:
        say(f"\nService registered; it may take a few seconds to start (log: {LOG_DIR})")
    say("\nDone! Type on the chatpad. Hold Green + Orange together to switch mouse mode on/off.")


def uninstall():
    import winreg
    say("Uninstalling the Xbox 360 Chatpad helper\n")
    _stop_everything()
    _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    say("  - background task removed")
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.DeleteValue(k, RUN_VALUE)
    except OSError:
        pass
    say("  - tray autostart removed")
    _restore_sas()
    for iid in winusb.find_controllers():
        if winusb.driver_of(iid).lower() == "winusb":
            say(f"  - {iid}: {winusb.revert(iid)}")
    shutil.rmtree(DATA_DIR, ignore_errors=True)
    say("  - settings and logs removed")
    if FROZEN and os.path.isdir(INSTALL_DIR):
        if os.path.normcase(os.path.dirname(sys.executable)) == os.path.normcase(INSTALL_DIR):
            # Can't delete our own running exe: remove the folder a moment after we exit.
            subprocess.Popen(f'cmd /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{INSTALL_DIR}"',
                             creationflags=NO_WINDOW, cwd=os.environ.get("SystemRoot", "C:\\"))
        else:
            shutil.rmtree(INSTALL_DIR, ignore_errors=True)
        say("  - program files removed")
    say("\nDone. The ViGEm Bus driver was left installed (other apps use it too);")
    say("remove it from Settings > Apps if you don't need it.")
