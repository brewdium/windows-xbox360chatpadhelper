"""Install / uninstall (install.py). System commands, the registry and Windows APIs are all faked."""
import os
import sys
import types
import xml.etree.ElementTree as ET

import pytest

from chatpad360 import install
from conftest import fast_time

REAL_RUN = install._run                            # captured before the safety fixture replaces it
REAL_RELAUNCH = install.relaunch_elevated


class FakeWinreg(types.ModuleType):
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ, KEY_SET_VALUE, KEY_WOW64_64KEY = 1, 2, 4
    REG_SZ, REG_DWORD = 1, 4

    def __init__(self):
        super().__init__("winreg")
        self.keys = {}                             # path -> {name: value}

    class _Key:
        def __init__(self, store):
            self.store = store

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def CreateKeyEx(self, root, path, res, access):
        return self._Key(self.keys.setdefault(path, {}))

    def OpenKey(self, root, path, res, access):
        if path not in self.keys:
            raise OSError("no key")
        return self._Key(self.keys[path])

    def QueryValueEx(self, k, name):
        if name not in k.store:
            raise OSError("no value")
        return k.store[name], None

    def SetValueEx(self, k, name, res, kind, value):
        k.store[name] = value

    def DeleteValue(self, k, name):
        if name not in k.store:
            raise OSError("no value")
        del k.store[name]

    def DeleteKeyEx(self, root, path, access, res):
        if path not in self.keys:
            raise OSError("no key")
        del self.keys[path]


@pytest.fixture
def reg(monkeypatch):
    r = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", r)
    return r


@pytest.fixture
def runs(monkeypatch):
    """Records commands instead of running them. Set .codes[name] to choose a return code."""
    rec = types.SimpleNamespace(cmds=[], codes={})

    def run(cmd, check=False):
        rec.cmds.append(cmd)
        code = next((c for k, c in rec.codes.items() if k in " ".join(cmd)), 0)
        if check and code:
            raise RuntimeError("failed")
        return types.SimpleNamespace(returncode=code, stdout="", stderr="")
    monkeypatch.setattr(install, "_run", run)
    monkeypatch.setattr(install, "time", fast_time())
    return rec


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    d = types.SimpleNamespace(install=tmp_path / "Program Files" / "Chatpad360", data=tmp_path / "ProgramData" / "Chatpad360")
    monkeypatch.setattr(install, "INSTALL_DIR", str(d.install))
    monkeypatch.setattr(install, "DATA_DIR", str(d.data))
    monkeypatch.setattr(install, "LOG_DIR", str(d.data / "logs"))
    monkeypatch.setattr(install, "INSTALLED_KEYMAP", str(d.data / "keymap.json"))
    return d


def test_real_run_and_errors(monkeypatch):
    monkeypatch.setattr(install.subprocess, "run",
                        lambda cmd, **kw: types.SimpleNamespace(returncode=1 if "bad" in cmd else 0, stdout="", stderr="nope"))
    assert REAL_RUN(["good"]).returncode == 0
    assert REAL_RUN(["bad"]).returncode == 1
    with pytest.raises(RuntimeError, match="nope"):
        REAL_RUN(["bad"], check=True)


def test_is_admin(monkeypatch):
    assert install.is_admin() in (True, False)
    monkeypatch.setattr(install.ctypes, "windll", None)
    assert install.is_admin() is False


def test_relaunch_elevated(monkeypatch):
    import win32event
    import win32process
    from win32com.shell import shell
    seen = {}
    monkeypatch.setattr(shell, "ShellExecuteEx", lambda **kw: seen.update(kw) or {"hProcess": 42})
    monkeypatch.setattr(win32event, "WaitForSingleObject", lambda h, t: 0)
    monkeypatch.setattr(win32process, "GetExitCodeProcess", lambda h: 3)
    assert REAL_RELAUNCH(["install"]) == 3
    assert seen["lpVerb"] == "runas" and "install --pause" in seen["lpParameters"]


def test_status_checks(runs):
    assert install.is_installed() is True and install.vigem_installed() is True
    runs.codes = {"schtasks": 1, "sc query": 1}
    assert install.is_installed() is False and install.vigem_installed() is False


def test_installed_command_and_working_dir(monkeypatch):
    assert install.installed_command(False, "x")[-1] == "x"
    assert install._working_dir() == install.source_root()
    monkeypatch.setattr(install, "FROZEN", True)
    assert install.installed_command(True, "tray") == [os.path.join(install.INSTALL_DIR, "chatpad360w.exe"), "tray"]
    assert install._working_dir() == install.INSTALL_DIR


def test_stop_and_start(runs):
    install._stop_everything()
    assert runs.cmds[0] == ["schtasks", "/End", "/TN", "Chatpad360"]
    kills = [c[-1] for c in runs.cmds if c[0] == "powershell"]
    assert any("service|worker" in k for k in kills) and any("tray" in k for k in kills)
    assert all(str(os.getpid()) in k for k in kills)    # never kills itself
    assert install.start_service().returncode == 0


def test_copy_program(monkeypatch, dirs, tmp_path, capsys):
    install._copy_program()                             # from source: nothing to copy
    assert "running from source" in capsys.readouterr().out
    monkeypatch.setattr(install, "FROZEN", True)
    here = tmp_path / "download"
    here.mkdir()
    monkeypatch.setattr(install.sys, "executable", str(here / "chatpad360.exe"))
    with pytest.raises(RuntimeError, match="must be next to"):
        install._copy_program()
    for name in ("chatpad360.exe", "chatpad360w.exe", "README.md"):
        (here / name).write_text(name)
    install._copy_program()
    assert sorted(os.listdir(dirs.install)) == ["README.md", "chatpad360.exe", "chatpad360w.exe"]
    monkeypatch.setattr(install.sys, "executable", str(dirs.install / "chatpad360.exe"))
    install._copy_program()
    assert "already running from" in capsys.readouterr().out


def test_setup_data_keeps_existing_keymap(runs, dirs):
    install._setup_data()
    assert (dirs.data / "keymap.json").exists() and (dirs.data / "logs").is_dir()
    (dirs.data / "keymap.json").write_text("{mine}")
    install._setup_data()
    assert (dirs.data / "keymap.json").read_text() == "{mine}"
    assert runs.cmds[-1][:2] == ["icacls", str(dirs.data / "keymap.json")]


@pytest.fixture
def fake_vgamepad(monkeypatch, tmp_path):
    mod = types.ModuleType("vgamepad")
    mod.__file__ = str(tmp_path / "vgamepad" / "__init__.py")
    monkeypatch.setitem(sys.modules, "vgamepad", mod)
    arch = "x64" if sys.maxsize > 2**32 else "x86"
    return tmp_path / "vgamepad" / "win" / "vigem" / "install" / arch / f"ViGEmBusSetup_{arch}.msi"


def test_ensure_vigem(runs, fake_vgamepad, capsys, monkeypatch, tmp_path):
    install._ensure_vigem()
    assert "already installed" in capsys.readouterr().out
    runs.codes = {"sc query": 1}
    install._ensure_vigem()
    assert "no bundled installer" in capsys.readouterr().out
    fake_vgamepad.parent.mkdir(parents=True)
    fake_vgamepad.write_text("msi")
    monkeypatch.setattr(install.tempfile, "gettempdir", lambda: str(tmp_path))
    install._ensure_vigem()
    assert "done" in capsys.readouterr().out and runs.cmds[-1][:2] == ["msiexec", "/i"]
    runs.codes = {"sc query": 1, "msiexec": 1603}
    install._ensure_vigem()
    assert "msiexec returned 1603" in capsys.readouterr().out


def test_swap_drivers(monkeypatch, capsys):
    monkeypatch.setattr(install.winusb, "find_controllers", lambda: [])
    install._swap_drivers()
    assert "no wired Xbox 360 controller" in capsys.readouterr().out
    monkeypatch.setattr(install.winusb, "find_controllers", lambda: ["USB\\PAD"])
    monkeypatch.setattr(install.winusb, "install_winusb", lambda iid: "switched to WinUSB")
    install._swap_drivers()
    assert "USB\\PAD: switched to WinUSB" in capsys.readouterr().out


def test_task_xml_is_valid_and_escaped(monkeypatch):
    monkeypatch.setattr(install, "installed_command", lambda w, *a: [r"C:\A&B <x>\chatpad360w.exe", *a])
    monkeypatch.setattr(install, "_working_dir", lambda: r"C:\A&B")
    root = ET.fromstring(install._task_xml().replace('encoding="UTF-16"', ""))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.find(".//t:Command", ns).text == r"C:\A&B <x>\chatpad360w.exe"
    assert root.find(".//t:Arguments", ns).text == "service"
    assert root.find(".//t:UserId", ns).text == "S-1-5-18"                   # SYSTEM
    assert root.find(".//t:BootTrigger", ns) is not None
    assert root.find(".//t:ExecutionTimeLimit", ns).text == "PT0S"


def test_register_task(runs, monkeypatch, tmp_path):
    monkeypatch.setattr(install.tempfile, "gettempdir", lambda: str(tmp_path))
    install._register_task()
    assert runs.cmds[0][:4] == ["schtasks", "/Create", "/TN", "Chatpad360"] and runs.cmds[1][1] == "/Run"
    assert not (tmp_path / "chatpad360-task.xml").exists()
    runs.codes = {"/Create": 1}
    with pytest.raises(RuntimeError):
        install._register_task()
    assert not (tmp_path / "chatpad360-task.xml").exists()


def test_register_tray(reg):
    install._register_tray()
    assert "tray" in reg.keys[install.RUN_KEY][install.RUN_VALUE]


def test_console_user(monkeypatch):
    ts = types.ModuleType("win32ts")
    ts.WTSUserName, ts.WTSDomainName = 1, 2
    ts.WTSGetActiveConsoleSessionId = lambda: 1
    names = {1: "alice", 2: "PC"}
    ts.WTSQuerySessionInformation = lambda srv, sid, what: names[what]
    monkeypatch.setitem(sys.modules, "win32ts", ts)
    assert install._console_user() == "PC\\alice"
    names[1] = ""
    assert install._console_user() is None
    ts.WTSGetActiveConsoleSessionId = lambda: (_ for _ in ()).throw(RuntimeError("no session"))
    assert install._console_user() is None


def test_start_tray_for_user(runs, monkeypatch, capsys):
    monkeypatch.setattr(install, "_console_user", lambda: None)
    install._start_tray_for_user()
    assert runs.cmds == []
    monkeypatch.setattr(install, "_console_user", lambda: "PC\\alice")
    install._start_tray_for_user()
    create = runs.cmds[0]
    assert create[create.index("/RU") + 1] == "PC\\alice" and "LIMITED" in create     # not elevated
    assert [c[1] for c in runs.cmds] == ["/Create", "/Run", "/Delete"]
    runs.cmds.clear()
    runs.codes = {"/Create": 1}
    install._start_tray_for_user()
    assert [c[1] for c in runs.cmds] == ["/Create", "/Delete"]


@pytest.mark.parametrize("before, during, after", [
    (None, 1, None),          # not set: allow services, then remove again
    (0, 1, 0),                # explicitly off
    (2, 3, 2),                # ease-of-access apps only: add services
    (1, 1, 1),                # already allowed: left alone
    (3, 3, 3),
])
def test_sas_policy_install_and_restore(reg, before, during, after):
    if before is not None:
        reg.keys[install.SAS_KEY] = {install.SAS_VALUE: before}
    install._allow_sas()
    assert reg.keys[install.SAS_KEY][install.SAS_VALUE] == during
    install._restore_sas()
    assert reg.keys[install.SAS_KEY].get(install.SAS_VALUE) == after
    assert install.OUR_KEY not in reg.keys


def test_restore_sas_when_value_already_gone(reg):
    reg.keys[install.OUR_KEY] = {"PreviousSoftwareSASGeneration": ""}
    reg.keys[install.SAS_KEY] = {}
    install._restore_sas()
    assert install.OUR_KEY not in reg.keys


def test_install_runs_every_step(monkeypatch, capsys):
    steps = []
    for name in ("_stop_everything", "_copy_program", "_setup_data", "_ensure_vigem", "_swap_drivers",
                 "_register_task", "_register_tray", "_allow_sas", "_start_tray_for_user"):
        monkeypatch.setattr(install, name, lambda n=name: steps.append(n))
    monkeypatch.setattr(install, "time", fast_time())
    replies = [None, {"status": "waiting for controller"}]
    monkeypatch.setattr(install.control, "request", lambda cmd: replies.pop(0))
    install.install()
    assert steps[0] == "_stop_everything" and len(steps) == 9
    assert "Service is running: waiting for controller" in capsys.readouterr().out
    monkeypatch.setattr(install.control, "request", lambda cmd: None)
    install.install()
    assert "may take a few seconds" in capsys.readouterr().out


def test_uninstall_reverses_everything(monkeypatch, runs, reg, dirs, capsys):
    reg.keys[install.RUN_KEY] = {install.RUN_VALUE: "x"}
    reg.keys[install.OUR_KEY] = {"PreviousSoftwareSASGeneration": ""}
    reg.keys[install.SAS_KEY] = {install.SAS_VALUE: 1}
    dirs.data.mkdir(parents=True)
    dirs.install.mkdir(parents=True)
    monkeypatch.setattr(install.winusb, "find_controllers", lambda: ["USB\\A", "USB\\B"])
    monkeypatch.setattr(install.winusb, "driver_of", lambda iid: "WINUSB" if iid == "USB\\A" else "xusb22")
    reverted = []
    monkeypatch.setattr(install.winusb, "revert", lambda iid: reverted.append(iid) or "back on xusb22")
    monkeypatch.setattr(install, "FROZEN", True)
    install.uninstall()
    assert reverted == ["USB\\A"]
    assert install.RUN_VALUE not in reg.keys[install.RUN_KEY] and install.SAS_VALUE not in reg.keys[install.SAS_KEY]
    assert not dirs.data.exists() and not dirs.install.exists()
    assert ["schtasks", "/Delete", "/TN", "Chatpad360", "/F"] in runs.cmds
    assert "ViGEm Bus driver was left installed" in capsys.readouterr().out


def test_uninstall_from_the_installed_copy_deletes_later(monkeypatch, runs, reg, dirs):
    dirs.install.mkdir(parents=True)
    monkeypatch.setattr(install.winusb, "find_controllers", lambda: [])
    monkeypatch.setattr(install, "FROZEN", True)
    monkeypatch.setattr(install.sys, "executable", str(dirs.install / "chatpad360.exe"))
    later = []
    monkeypatch.setattr(install.subprocess, "Popen", lambda cmd, **kw: later.append(cmd))
    install.uninstall()
    assert dirs.install.exists() and "rmdir /s /q" in later[0]     # can't delete our own running exe yet
