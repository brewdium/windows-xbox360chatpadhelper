"""Tray icon (tray.py), with pystray replaced by a fake that lets the test click menu items."""
import types

import pytest

from chatpad360 import control, install, tray
from conftest import wait_for


class FakeMenuItem:
    def __init__(self, text, action, enabled=True, checked=None):
        self.text, self.action, self.enabled, self.checked = text, action, enabled, checked

    def label(self):
        return self.text(self) if callable(self.text) else self.text


class FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = [i for i in items if isinstance(i, FakeMenuItem)]


class FakeIcon:
    script = None                                     # called with the icon from run()

    def __init__(self, name, icon, title):
        self.name, self.icon, self.title, self.menu, self.updates, self.stopped = name, icon, title, None, 0, False

    def update_menu(self):
        self.updates += 1

    def run(self):
        FakeIcon.script(self)

    def stop(self):
        self.stopped = True

    def click(self, label):
        item = next(i for i in self.menu.items if i.label().startswith(label))
        item.action(self, item)
        return item


@pytest.fixture
def pystray(monkeypatch, tmp_path):
    monkeypatch.setattr(tray, "pystray", types.SimpleNamespace(Icon=FakeIcon, Menu=FakeMenu, MenuItem=FakeMenuItem))
    monkeypatch.setattr(tray, "to_file", lambda p: None)
    opened = []
    monkeypatch.setattr(tray.subprocess, "Popen", lambda cmd: opened.append(cmd))
    monkeypatch.setattr(tray.os, "startfile", lambda p: opened.append(p), raising=False)
    return opened


def test_make_icon_colours():
    img = tray.make_icon(tray.COLORS["mouse"])
    assert img.size == (64, 64) and img.getpixel((4, 30))[:3] == (0x58, 0xA6, 0xFF)


def test_remote_backend_uses_the_service(monkeypatch):
    replies = []
    monkeypatch.setattr(control, "request", lambda cmd="status": replies.append(cmd) or None)
    b = tray.RemoteBackend()
    assert b.snapshot()["status"] == "service not responding"
    assert b.command("pause") is None and replies == ["status", "pause"]
    b.stop()


def test_local_backend_runs_the_driver(monkeypatch):
    started = []

    def fake_run(args, state):
        started.append(args)
        raise RuntimeError("no libusb")
    monkeypatch.setattr(tray, "run", fake_run)
    b = tray.LocalBackend()
    assert wait_for(lambda: b.snapshot()["status"] == "error: no libusb")
    assert b.command("mode toggle")["mode"] == "mouse"
    b.stop()
    assert b.state.stop.is_set() and not started[0].learn


def test_tray_in_service_mode(pystray, monkeypatch):
    monkeypatch.setattr(install, "is_installed", lambda: True)
    state = {"status": "connected", "paused": False, "mode": "gamepad"}

    def request(cmd="status"):
        if cmd == "mode toggle":
            state["mode"] = "mouse" if state["mode"] == "gamepad" else "gamepad"
        elif cmd in ("pause", "resume"):
            state["paused"] = cmd == "pause"
        elif cmd == "reload":
            return {"error": "busy"}
        return dict(state)
    monkeypatch.setattr(control, "request", request)
    seen = {}

    def script(icon):
        assert wait_for(lambda: icon.title == "Xbox 360 Chatpad: connected")
        icon.click("Mouse mode")
        assert icon.title.endswith("- mouse mode") and icon.menu.items[1].checked(None)
        icon.click("Pause chatpad typing")
        assert "typing paused" in icon.title
        icon.click("Pause chatpad typing")
        icon.click("Reload keymap")                    # an error reply changes nothing
        icon.click("Edit keymap")
        icon.click("Open log folder")
        seen["status"] = icon.menu.items[0].label()
        seen["last"] = icon.menu.items[-1].label()
        icon.click("Hide tray icon")
        seen["stopped"] = icon.stopped
    FakeIcon.script = script
    tray.main()
    assert seen == {"status": "Status: connected", "last": "Hide tray icon", "stopped": True}
    assert pystray[0][0] == "notepad.exe"


def test_tray_in_portable_mode(pystray, monkeypatch):
    monkeypatch.setattr(install, "is_installed", lambda: False)
    monkeypatch.setattr(control, "request", lambda cmd="status": None)

    def fake_run(args, state):
        state.set_status("waiting for controller")
        state.stop.wait(5)
    monkeypatch.setattr(tray, "run", fake_run)
    seen = {}

    def script(icon):
        assert wait_for(lambda: "waiting for controller" in icon.title)
        icon.click("Open log folder")
        seen["last"] = icon.menu.items[-1].label()
        icon.click("Exit")
    FakeIcon.script = script
    tray.main()
    assert seen["last"] == "Exit"
