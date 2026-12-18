"""Driver (driver.py): State, keymap loading, the USB Controller, VirtualPad, the read loops and run()."""
import json
import queue
import sys
import threading
import time
import types

import pytest
import usb.core

from chatpad360 import driver, inject
from conftest import FakeKB, FakeMouse, fast_time, pad_report, wait_for


# ----------------------------------------------------------------------------------- fakes


def usb_error(msg="No such device (it may have been disconnected)", errno=19):
    return usb.core.USBError(msg, None, errno)


class FakeDev:
    """A wired controller with a chatpad, as seen through pyusb."""

    def __init__(self, bcd=0x114):
        self.bcdDevice = bcd
        self.ctrl_log, self.writes = [], []
        self.reads = {driver.EP_PAD_IN: queue.Queue(), driver.EP_CHAT_IN: queue.Queue()}
        self.fail_ctrl = None        # callable(rt, req, val, idx) -> exception or None
        self.fail_write = None
        self.configured = False

    def set_configuration(self):
        self.configured = True

    def ctrl_transfer(self, rt, req, val, idx, data=None, timeout=None):
        if self.fail_ctrl:
            e = self.fail_ctrl(rt, req, val, idx)
            if e:
                raise e
        self.ctrl_log.append((rt, req, val, idx, data))
        return bytes([0, 0]) if rt & 0x80 else None

    def write(self, ep, data, timeout=None):
        if self.fail_write:
            raise self.fail_write
        self.writes.append(bytes(data))

    def read(self, ep, n, timeout=None):
        try:
            item = self.reads[ep].get(timeout=0.01)
        except queue.Empty:
            raise usb.core.USBTimeoutError("timeout", None, 10060)
        if isinstance(item, Exception):
            raise item
        return item

    def feed(self, ep, *items):
        for it in items:
            self.reads[ep].put(it)

    def leds(self):
        return [v for rt, req, v, idx, d in self.ctrl_log if rt == 0x41 and v in (0, 1, 2, 3, 8, 9, 10, 11)]


class FakePad:
    """Stands in for vgamepad's VX360Gamepad (ViGEmBus isn't needed for tests)."""
    instances = []
    register_failures = 0

    def __init__(self):
        self.report = types.SimpleNamespace()
        self.updates, self.resets, self.closed, self.cmp_func = 0, 0, False, None
        FakePad.instances.append(self)

    def register_notification(self, callback_function):
        if FakePad.register_failures:
            FakePad.register_failures -= 1
            raise RuntimeError("VIGEM_ERROR_TARGET_NOT_PLUGGED_IN")
        self.cmp_func = callback_function

    def update(self):
        self.updates += 1

    def reset(self):
        self.resets += 1

    def close(self):
        self.closed = True


@pytest.fixture
def fakes(monkeypatch):
    monkeypatch.setattr(driver.usb.util, "claim_interface", lambda dev, i: None)
    monkeypatch.setattr(driver.usb.util, "dispose_resources", lambda dev: None)
    monkeypatch.setattr(driver, "time", fast_time())
    FakePad.instances, FakePad.register_failures = [], 0
    monkeypatch.setattr(driver, "_closable_pad_class", lambda: FakePad)
    return types.SimpleNamespace(pads=FakePad.instances)


# ----------------------------------------------------------------------------------- State


def test_state_modes_and_callbacks():
    st, seen = driver.State(), []
    st.on_status = lambda s: seen.append(("status", s))
    st.on_mode = lambda m: seen.append(("mode", m))
    st.set_status("connected")
    st.toggle_mode()
    st.toggle_mode()
    assert st.mode == "gamepad"
    assert seen == [("status", "connected"), ("mode", "mouse"), ("status", "connected"),
                    ("mode", "gamepad"), ("status", "connected")]
    assert st.snapshot() == {"status": "connected", "paused": False, "mode": "gamepad"}
    with pytest.raises(ValueError):
        st.set_mode("banana")


# ----------------------------------------------------------------------------------- keymap


def test_merge_fills_missing_entries_but_keeps_user_changes(cfg):
    merged = driver._merge(cfg, {"green": {"q": "?"}, "mouse": {"pointer_speed": 99}})
    assert merged["green"]["q"] == "?" and merged["green"]["1"] == "vk:f1"
    assert merged["mouse"]["pointer_speed"] == 99 and merged["mouse"]["buttons"]["x"] == "ctrl"
    assert driver._merge(cfg, {"mouse": {"buttons": {"a": "enter"}}})["mouse"]["buttons"] == {"a": "enter"}


def test_merge_ignores_a_section_that_is_not_an_object(cfg):
    """A keymap with "green": null (or a list) must not crash the driver: the default section is used."""
    merged = driver._merge(cfg, {"green": None, "orange": [1, 2]})
    assert merged["green"] == cfg["green"] and merged["orange"] == cfg["orange"]


def test_load_keymap_merges_with_default(tmp_path, cfg):
    p = tmp_path / "keymap.json"
    p.write_text(json.dumps({"base": {"q": "w"}}), encoding="utf-8")
    loaded = driver.load_keymap(str(p))
    assert loaded["base"]["q"] == "w" and loaded["base"]["a"] == "a" and loaded["scancodes"] == cfg["scancodes"]


def test_load_keymap_without_default(tmp_path, monkeypatch):
    p = tmp_path / "keymap.json"
    p.write_text('{"x": 1}', encoding="utf-8")
    monkeypatch.setattr(driver, "DEFAULT_KEYMAP", str(tmp_path / "missing.json"))
    assert driver.load_keymap(str(p)) == {"x": 1}


def test_load_keymap_errors(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        driver.load_keymap(str(p))
    with pytest.raises(OSError):
        driver.load_keymap(str(tmp_path / "nope.json"))


def test_bundled_keymap_is_consistent(cfg):
    """Every key the default keymap uses must exist, or that key would do nothing."""
    names = set(cfg["scancodes"].values())
    assert len(cfg["scancodes"]) == 43 and set(cfg["base"]) == names
    for vk_name in cfg["base"].values():
        assert vk_name in inject.VK
    for layer in ("green", "orange"):
        for key, v in cfg[layer].items():
            assert key in names
            if v.startswith("vk:"):
                assert v[3:] in inject.VK


# ----------------------------------------------------------------------------------- VirtualPad


def test_virtual_pad_reports_and_feedback(fakes):
    ctrl = types.SimpleNamespace(rumbles=[], players=[], ring_follows_player=True)
    ctrl.rumble = lambda l, s: ctrl.rumbles.append((l, s))
    ctrl.player_led = lambda n: ctrl.players.append(n)
    vp = driver.VirtualPad(ctrl)
    pad = fakes.pads[0]
    b = pad_report(b2=0x01, b3=0x10, lt=7, rt=9, lx=-5, ly=6, rx=7, ry=-8)
    vp.report(b)
    vp.report(b)                                   # duplicates aren't resent
    r = pad.report
    assert (r.wButtons, r.bLeftTrigger, r.bRightTrigger) == (0x1001, 7, 9)
    assert (r.sThumbLX, r.sThumbLY, r.sThumbRX, r.sThumbRY) == (-5, 6, 7, -8) and pad.updates == 1
    vp.neutral()
    assert pad.resets == 1 and pad.updates == 2 and vp.last is None
    pad.cmp_func(None, None, 200, 100, 2, None)    # a game asks for rumble and player 3
    pad.cmp_func(None, None, 0, 0, 2, None)
    ctrl.ring_follows_player = False
    pad.cmp_func(None, None, 0, 0, 1, None)
    assert ctrl.rumbles == [(200, 100), (0, 0), (0, 0)] and ctrl.players == [2] and vp.player == 1
    vp.close()
    vp.close()
    assert pad.closed and vp.pad is None


def test_virtual_pad_retries_rumble_registration(fakes):
    FakePad.register_failures = 3
    vp = driver.VirtualPad(types.SimpleNamespace())
    assert vp.pad.cmp_func is not None and len(fakes.pads) == 1


def test_virtual_pad_gives_up_and_unplugs(fakes):
    FakePad.register_failures = 100
    with pytest.raises(RuntimeError):
        driver.VirtualPad(types.SimpleNamespace())
    assert fakes.pads[0].closed                    # no ghost pad left behind


def test_closable_pad_removes_target(monkeypatch):
    """The real ClosablePad, against a fake vgamepad (so ViGEmBus isn't needed)."""
    calls = []

    class X360:
        fail = False

        def __init__(self):
            self._busp, self._devicep = "bus", "dev"
            if X360.fail:
                raise RuntimeError("could not connect")

        def unregister_notification(self):
            calls.append("unregister")
            raise RuntimeError("already gone")

    vcli = types.SimpleNamespace(vigem_target_remove=lambda b, d: calls.append(("remove", b, d)),
                                 vigem_target_free=lambda d: calls.append(("free", d)))
    vg = types.ModuleType("vgamepad")
    vg.VX360Gamepad = X360
    win = types.ModuleType("vgamepad.win")
    win.vigem_client = vcli
    monkeypatch.setitem(sys.modules, "vgamepad", vg)
    monkeypatch.setitem(sys.modules, "vgamepad.win", win)
    monkeypatch.setitem(sys.modules, "vgamepad.win.vigem_client", vcli)
    vg.win = win
    cls = driver._closable_pad_class()
    pad = cls()
    pad.cmp_func = object()
    pad.close()
    pad.close()                                    # second close does nothing
    assert calls == ["unregister", ("remove", "bus", "dev"), ("free", "dev")]
    calls.clear()
    X360.fail = True
    with pytest.raises(RuntimeError):
        cls()                                      # failed create still removes the half-made pad
    assert ("remove", "bus", "dev") in calls


# ----------------------------------------------------------------------------------- Controller


@pytest.fixture
def dev(fakes):
    return FakeDev()


def test_controller_claims_and_inits_chatpad(dev):
    c = driver.Controller(dev)
    dev.fail_ctrl = lambda rt, req, val, idx: usb_error("Pipe error", 32) if req == 0xA9 else None
    c.init_chatpad()
    assert dev.configured
    assert [(rt, req, val, idx) for rt, req, val, idx, d in dev.ctrl_log] == [
        (0xC0, 0xA1, 0, 0xE416), (0x40, 0xA1, 0, 0xE416), (0xC0, 0xA1, 0, 0xE416),
        (0x41, 0x00, 0x1F, 2), (0x41, 0x00, 0x1E, 2), (0x41, 0x00, 0x1B, 2)]
    assert dev.ctrl_log[1][4] == bytes([0x09, 0x00])


def test_older_controller_gets_other_init_bytes(fakes):
    d = FakeDev(bcd=0x110)
    driver.Controller(d, raw=True).init_chatpad()
    assert (0x40, 0xA1, 0, 0xE416, bytes([0x01, 0x02])) in d.ctrl_log


def test_ctrl_errors_propagate_unless_allowed(dev):
    c = driver.Controller(dev)
    dev.fail_ctrl = lambda *a: usb_error()
    with pytest.raises(usb.core.USBError):
        c.ctrl(0x41, 0, 0, 2)
    assert c.ctrl(0x41, 0, 0, 2, fail_ok=True) is None


def test_leds_rumble_and_ring(dev, capsys):
    c = driver.Controller(dev)
    c.set_led("shift", True)
    c.set_led("people", False)
    c.rumble(10, 20)
    c.player_led(2)
    c.ring(driver.RING_ROTATING)
    assert dev.leds() == [0x08, 0x03]
    assert dev.writes == [bytes([0, 8, 0, 10, 20, 0, 0, 0]), bytes([1, 3, 8]), bytes([1, 3, 0x0A])]
    dev.fail_ctrl = lambda *a: usb_error()
    dev.fail_write = usb_error()
    c.set_led("shift", True)
    c.rumble(1, 1)
    assert capsys.readouterr().out.count("failed") == 2
    c.alive = False                                # after a disconnect: expected, so not logged
    c.set_led("shift", True)
    c.rumble(1, 1)
    assert "failed" not in capsys.readouterr().out


def test_read_timeout_error_and_close(dev, capsys):
    c = driver.Controller(dev)
    dev.feed(driver.EP_CHAT_IN, bytes([0, 0, 0x27, 0, 0]))
    assert c.read(driver.EP_CHAT_IN) == bytes([0, 0, 0x27, 0, 0])
    assert c.read(driver.EP_CHAT_IN) is None and c.alive          # timeout: still alive
    dev.feed(driver.EP_CHAT_IN, usb_error(), usb_error())
    assert c.read(driver.EP_CHAT_IN) is None and not c.alive
    assert c.read(driver.EP_CHAT_IN) is None
    assert capsys.readouterr().out.count("read 0x84 failed") == 1  # logged once
    c.close()
    assert dev.writes[-1] == bytes([0, 8, 0, 0, 0, 0, 0, 0])


def test_close_survives_errors(dev):
    c = driver.Controller(dev)
    dev.fail_ctrl = lambda *a: RuntimeError("boom")
    c.close()
    assert not c.alive


def test_keepalive_alternates_and_reinits(dev, capsys):
    c = driver.Controller(dev)
    c.need_init.set()
    fails = {"n": 1}

    def fail(rt, req, val, idx):
        if req == 0xA1 and fails["n"]:
            fails["n"] -= 1
            return usb_error("stall", 32)
        if len(dev.ctrl_log) > 14:
            return usb_error()                     # unplugged: the loop ends
    dev.fail_ctrl = fail
    c.keepalive_loop()
    assert "chatpad init failed" in capsys.readouterr().out and not c.alive
    vals = [v for rt, req, v, idx, d in dev.ctrl_log if rt == 0x41 and v in (0x1E, 0x1F)]
    assert vals[:2] == [0x1F, 0x1E]


def test_keepalive_ignores_other_errors(dev):
    c = driver.Controller(dev)
    n = {"calls": 0}

    def fail(*a):
        n["calls"] += 1
        if n["calls"] > 3:
            c.alive = False
        return usb_error("busy", 16)
    dev.fail_ctrl = fail
    c.keepalive_loop()
    assert n["calls"] >= 3


# ----------------------------------------------------------------------------------- loops


def test_pad_loop_routes_reports_and_tracks_chatpad(dev, capsys):
    c = driver.Controller(dev, raw=True)
    vpad = types.SimpleNamespace(got=[], report=lambda b: vpad.got.append(b))
    mouse = types.SimpleNamespace(got=[], report=lambda b: mouse.got.append(b))
    st = driver.State()
    slot = types.SimpleNamespace(vpad=vpad)
    r = pad_report(b3=0x10)
    dev.feed(driver.EP_PAD_IN, r, bytes([8, 3, 1]), bytes([8, 3, 0]), bytes([8, 3, 1]), bytes([0x99]))
    t = threading.Thread(target=driver.pad_loop, args=(c, slot, mouse, st))
    t.start()
    assert wait_for(lambda: dev.reads[driver.EP_PAD_IN].empty())
    time.sleep(0.05)
    st.mode = "mouse"
    dev.feed(driver.EP_PAD_IN, r, usb_error())
    t.join(2)
    out = capsys.readouterr().out
    assert vpad.got == [r] and mouse.got == [r]
    assert "chatpad attached" in out and "chatpad detached" in out and "PAD " in out
    assert c.need_init.is_set()                    # re-attached after a detach: wake it again


def test_pad_loop_survives_a_bad_report(dev, capsys):
    """An error while handling one report must not stop the gamepad for good."""
    c = driver.Controller(dev)
    calls = []

    def report(b):
        calls.append(b)
        if len(calls) == 1:
            raise RuntimeError("ViGEm hiccup")
    slot = types.SimpleNamespace(vpad=types.SimpleNamespace(report=report))
    dev.feed(driver.EP_PAD_IN, pad_report(b3=1), pad_report(b3=2), usb_error())
    driver.pad_loop(c, slot, None, driver.State())
    assert len(calls) == 2 and "ViGEm hiccup" in capsys.readouterr().out


def test_chat_loop_feeds_chatpad(dev, cfg, capsys):
    c = driver.Controller(dev, raw=True)
    kb = FakeKB()
    from chatpad360.chatpad import Chatpad
    cp = Chatpad(cfg, kb, lambda *a: None)
    dev.feed(driver.EP_CHAT_IN, bytes([0, 0, 0x27, 0, 0]), bytes([0, 0, 0, 0, 0]), bytes([0xF0, 3]), usb_error())
    driver.chat_loop(c, cp)
    assert kb.out == ["+q", "-q"] and "CHAT" in capsys.readouterr().out


def test_chat_loop_survives_a_bad_packet(dev, cfg, capsys):
    c = driver.Controller(dev)
    calls = []

    class Boom:
        def tick(self):
            pass

        def packet(self, *a):
            calls.append(a)
            if len(calls) == 1:
                raise KeyError("x")
    dev.feed(driver.EP_CHAT_IN, bytes([0, 0, 0x27, 0, 0]), bytes([0, 0, 0, 0, 0]), usb_error())
    driver.chat_loop(c, Boom())
    assert len(calls) == 2 and "chatpad packet" in capsys.readouterr().out


def test_find_device(monkeypatch):
    seen = {}
    monkeypatch.setattr(driver.libusb_package, "find", lambda **kw: seen.update(kw) or "dev")
    assert driver.find_device() == "dev" and seen == {"idVendor": 0x045E, "idProduct": 0x028E}


# ----------------------------------------------------------------------------------- run()


def _args(**kw):
    base = dict(keymap=None, learn=False, raw=False, no_gamepad=False)
    base.update(kw)
    return types.SimpleNamespace(**base)


def _start(args, state):
    t = threading.Thread(target=driver.run, args=(args, state), daemon=True)
    t.start()
    return t


def test_run_types_switches_modes_and_reconnects(fakes, monkeypatch, user32, capsys):
    devices = [None, FakeDev(), FakeDev()]
    monkeypatch.setattr(driver, "find_device", lambda: devices.pop(0) if len(devices) > 1 else devices[0])
    sas = []
    monkeypatch.setattr(inject, "send_sas", lambda: sas.append(1) or True)
    st, statuses = driver.State(), []
    st.on_status = statuses.append
    t = _start(_args(), st)

    assert wait_for(lambda: st.status == "connected" and fakes.pads)
    first = fakes.pads[0]
    st.toggle_mode()                               # e.g. from the tray menu
    assert first.resets == 1
    st.toggle_mode()
    st.reload.set()                                # reload: reconnects to the same device
    assert wait_for(lambda: len(fakes.pads) == 2)
    assert first.closed
    st.stop.set()
    t.join(5)
    out = capsys.readouterr().out
    assert "waiting for controller" in out and "reloading keymap" in out and "mode: mouse" in out
    assert "waiting for controller" in statuses and sas == []


def test_run_end_to_end_typing_mouse_and_disconnect(fakes, monkeypatch, user32, capsys):
    d = FakeDev()
    found = [d, None]
    monkeypatch.setattr(driver, "find_device", lambda: found.pop(0) if len(found) > 1 else found[0])
    sas = []
    monkeypatch.setattr(inject, "send_sas", lambda: sas.append(1) or True)
    st = driver.State()
    t = _start(_args(), st)
    assert wait_for(lambda: st.status == "connected" and fakes.pads)
    d.feed(driver.EP_CHAT_IN, bytes([0, 0, 0x27, 0, 0]), bytes([0, 0, 0, 0, 0]))       # Q
    assert wait_for(lambda: user32.keys() == ["+q", "-q"])
    d.feed(driver.EP_CHAT_IN, bytes([0, 2, 0, 0, 0]), bytes([0, 6, 0, 0, 0]), bytes([0, 0, 0, 0, 0]))
    assert wait_for(lambda: st.mode == "mouse")                                         # Green+Orange
    assert bytes([1, 3, driver.RING_ROTATING]) in d.writes
    d.feed(driver.EP_PAD_IN, pad_report(b2=0x10), pad_report())                         # Start
    assert wait_for(lambda: sas == [1])
    d.feed(driver.EP_PAD_IN, pad_report(b3=0x10), pad_report())                         # A = Enter
    assert wait_for(lambda: user32.keys()[-2:] == ["+enter", "-enter"])
    d.feed(driver.EP_CHAT_IN, usb_error())                                              # unplugged
    assert wait_for(lambda: st.status in ("disconnected", "waiting for controller"))
    st.stop.set()
    t.join(5)
    assert "controller disconnected" in capsys.readouterr().out
    assert fakes.pads[0].closed


def test_run_mouse_mode_before_pad_exists_and_late_pad(fakes, monkeypatch):
    FakePad.register_failures = 25                 # first attempt fails, the retry works
    d = FakeDev()
    monkeypatch.setattr(driver, "find_device", lambda: d)
    st = driver.State()
    st.mode = "mouse"
    t = _start(_args(), st)
    assert wait_for(lambda: len(fakes.pads) == 2 and st.status == "connected", 5)
    assert fakes.pads[0].closed and fakes.pads[1].resets == 1      # created in mouse mode: neutral
    st.stop.set()
    t.join(5)


def test_run_without_virtual_gamepad_and_learn_mode(fakes, monkeypatch, capsys):
    d = FakeDev()
    monkeypatch.setattr(driver, "find_device", lambda: d)
    st = driver.State()
    t = _start(_args(no_gamepad=True, learn=True), st)
    assert wait_for(lambda: st.status == "connected")
    st.set_mode("mouse")
    d.feed(driver.EP_PAD_IN, pad_report(b2=0x10), pad_report())
    seen = []
    assert wait_for(lambda: seen.append(capsys.readouterr().out) or "not sent in learn mode" in "".join(seen))
    st.stop.set()
    t.join(5)
    assert fakes.pads == []


def test_run_reports_missing_sas(fakes, monkeypatch, capsys):
    d = FakeDev()
    monkeypatch.setattr(driver, "find_device", lambda: d)
    monkeypatch.setattr(inject, "send_sas", lambda: False)
    st = driver.State()
    st.mode = "mouse"
    t = _start(_args(no_gamepad=True), st)
    assert wait_for(lambda: st.status == "connected")
    d.feed(driver.EP_PAD_IN, pad_report(b2=0x10), pad_report())
    seen = []
    assert wait_for(lambda: seen.append(capsys.readouterr().out) or "not available" in "".join(seen))
    st.stop.set()
    t.join(5)


def test_run_keymap_error(monkeypatch, fakes, tmp_path):
    p = tmp_path / "k.json"
    p.write_text("{oops", encoding="utf-8")
    st = driver.State()
    t = _start(_args(keymap=str(p)), st)
    assert wait_for(lambda: st.status == "keymap error - see log")
    st.stop.set()
    t.join(5)


def test_run_device_that_cannot_be_opened(monkeypatch, fakes):
    class Broken(FakeDev):
        def set_configuration(self):
            raise NotImplementedError("no backend")
    monkeypatch.setattr(driver, "find_device", lambda: Broken())
    st = driver.State()
    t = _start(_args(), st)
    assert wait_for(lambda: st.status == "waiting for controller")
    st.stop.set()
    t.join(5)


def test_run_pad_created_after_disconnect_is_closed(fakes, monkeypatch):
    """If the controller vanishes while the virtual pad is still being created, the new pad is removed."""
    d = FakeDev()
    gate = threading.Event()
    made = []

    class SlowPad(FakePad):
        def __init__(self):
            gate.wait(5)
            super().__init__()
            made.append(self)
    monkeypatch.setattr(driver, "_closable_pad_class", lambda: SlowPad)
    found = [d, None]
    monkeypatch.setattr(driver, "find_device", lambda: found.pop(0) if len(found) > 1 else found[0])
    st = driver.State()
    t = _start(_args(), st)
    assert wait_for(lambda: st.status.startswith("connected"))
    d.feed(driver.EP_CHAT_IN, usb_error())
    assert wait_for(lambda: st.status in ("disconnected", "waiting for controller"))
    gate.set()
    assert wait_for(lambda: made and made[0].closed)
    st.stop.set()
    t.join(5)
