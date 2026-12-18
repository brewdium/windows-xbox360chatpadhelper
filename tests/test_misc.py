"""Small modules (paths, log, confirm_keys) and repository checks."""
import json
import os
import sys
import types

import pytest

from chatpad360 import __version__, confirm_keys, log, paths
from conftest import ROOT


# ----------------------------------------------------------------------------------- paths


def test_paths_from_source():
    assert paths.keymap_path() in (paths.INSTALLED_KEYMAP, paths.DEFAULT_KEYMAP)
    assert os.path.exists(paths.DEFAULT_KEYMAP)
    cmd = paths.self_command(False, "status")
    assert cmd[1:] == ["-m", "chatpad360", "status"] and cmd[0] == sys.executable
    assert paths.self_command(True)[0].endswith("pythonw.exe")
    assert paths.source_root() == ROOT


def test_paths_when_frozen(monkeypatch):
    monkeypatch.setattr(paths, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", r"C:\x\chatpad360.exe")
    assert paths.self_command(True, "tray") == [r"C:\x\chatpad360w.exe", "tray"]
    assert paths.self_command(False) == [r"C:\x\chatpad360.exe"]


def test_keymap_path_prefers_installed(monkeypatch, tmp_path):
    p = tmp_path / "keymap.json"
    monkeypatch.setattr(paths, "INSTALLED_KEYMAP", str(p))
    assert paths.keymap_path() == paths.DEFAULT_KEYMAP
    p.write_text("{}")
    assert paths.keymap_path() == str(p)


# ----------------------------------------------------------------------------------- log


def test_log_line_format(capsys):
    log.log("hello", 42)
    line = capsys.readouterr().out
    assert line.endswith("hello 42\n") and line[4] == "-" and line[13] == ":"


def test_log_never_raises(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)           # windowed exe without a console
    log.log("nowhere to print")


def test_to_file_and_rotation(tmp_path):
    path = tmp_path / "logs" / "x.log"
    f = log.to_file(str(path))
    log.log("first")
    f.close()
    path.write_text("x" * 50)
    f = log.to_file(str(path), max_bytes=10)
    log.log("second")
    f.close()
    assert (tmp_path / "logs" / "x.log.old").read_text() == "x" * 50
    assert "second" in path.read_text()


def test_to_file_rotation_failure_is_ignored(tmp_path, monkeypatch):
    path = tmp_path / "x.log"
    path.write_text("x" * 50)

    def locked(a, b):
        raise PermissionError("in use")
    monkeypatch.setattr(log.os, "replace", locked)
    log.to_file(str(path), max_bytes=10).close()
    assert path.exists()


# ----------------------------------------------------------------------------------- confirm_keys


class ScriptedController:
    """Plays back key presses for confirm-keys: each wanted key is pressed, then released."""
    presses = []

    def __init__(self, dev):
        self.alive, self.closed = True, False
        self.queue = []
        for mod, k in ScriptedController.presses:
            self.queue += [bytes([0, mod, k, 0, 0]), bytes([0, 0, 0, 0, 0])]

    def init_chatpad(self):
        pass

    def keepalive_loop(self):
        pass

    def read(self, ep):
        if self.queue:
            return self.queue.pop(0)
        self.alive = False
        return None

    def close(self):
        self.closed = True


@pytest.fixture
def ck(monkeypatch, tmp_path):
    monkeypatch.setattr(confirm_keys, "find_device", lambda: object())
    monkeypatch.setattr(confirm_keys, "Controller", ScriptedController)
    monkeypatch.setattr(confirm_keys, "USER_LOG_DIR", str(tmp_path))
    return tmp_path


def test_confirm_keys_all_match(ck, capsys):
    ScriptedController.presses = [(0, 0x27), (0, 0x26), (0x02, 0)]       # q, w, green
    assert confirm_keys.main(["q", "w", "green"]) == 0
    out = capsys.readouterr().out
    assert "3/3 keys matched" in out
    assert json.loads((ck / "confirm_results.json").read_text())["q"]["code1"] == 0x27


def test_confirm_keys_mismatch(ck, capsys):
    ScriptedController.presses = [(0, 0x26), (0x01, 0x27)]               # w instead of q; shift + key
    assert confirm_keys.main(["q", "shift"]) == 1
    out = capsys.readouterr().out
    assert "MISMATCH key 0x26" in out and "mismatches: ['q', 'shift']" in out


def test_confirm_keys_without_controller(monkeypatch, capsys):
    monkeypatch.setattr(confirm_keys, "find_device", lambda: None)
    assert confirm_keys.main() == 1
    monkeypatch.setattr(confirm_keys, "find_device", lambda: object())

    def busy(dev):
        raise RuntimeError("Access denied")
    monkeypatch.setattr(confirm_keys, "Controller", busy)
    assert confirm_keys.main() == 1
    assert "stop it first" in capsys.readouterr().out


def test_confirm_keys_ctrl_c(ck, monkeypatch, capsys):
    ScriptedController.presses = [(0, 0x27)]

    def interrupt(*a, **kw):
        raise KeyboardInterrupt
    monkeypatch.setattr(confirm_keys.time, "sleep", interrupt)
    confirm_keys.main(["q", "w"])
    assert "stopped" in capsys.readouterr().out


# ----------------------------------------------------------------------------------- repository


def test_readme_names_the_current_release():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        assert f"Chatpad360-{__version__}.zip" in f.read(), \
            f"README install step doesn't mention Chatpad360-{__version__}.zip"


def test_every_documented_mouse_button_exists(cfg):
    from chatpad360.inject import VK
    from chatpad360.mouse import BUTTON_BITS, CLICKS, SAS
    for button, key in cfg["mouse"]["buttons"].items():
        assert button in BUTTON_BITS
        assert key == SAS or key in CLICKS or all(k in VK for k in key.split("+"))


def test_version_is_semver():
    parts = __version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)
