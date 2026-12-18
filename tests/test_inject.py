"""Keyboard / mouse injection (inject.py), against a recording stand-in for user32 (nothing is really typed)."""
import ctypes
import types

from chatpad360 import inject
from chatpad360.driver import State
from chatpad360.inject import send_sas as real_send_sas     # captured before the safety fixture replaces it


def test_vk_and_extended_flag(user32):
    kb = inject.Keyboard()
    kb.vk(inject.VK["q"])
    kb.vk(inject.VK["left"])
    kb.vk(inject.VK["left"], up=True)
    kb.vk(inject.VK["q"], up=True)
    kb.vk(inject.VK["q"], up=True)                        # not down: ignored
    assert user32.keys() == ["+q", "+left", "-left", "-q"]
    flags = [b[0].u.ki.dwFlags for b in user32.sent]
    assert flags == [0, inject.KEYEVENTF_EXTENDEDKEY, inject.KEYEVENTF_EXTENDEDKEY | inject.KEYEVENTF_KEYUP,
                     inject.KEYEVENTF_KEYUP]


def test_text_including_characters_outside_the_bmp(user32):
    kb = inject.Keyboard()
    kb.text("é☺")
    kb.text("😀")                                          # a surrogate pair: two UTF-16 units, down + up each
    assert user32.keys() == ["'é", "'☺", "'\ud83d", "'\ude00"]
    assert len(user32.sent[1]) == 4


def test_pause_blocks_new_keys_but_still_releases(user32):
    st = State()
    kb = inject.Keyboard(state=st)
    kb.vk(inject.VK["a"])
    st.paused = True
    kb.vk(inject.VK["b"])
    kb.text("x")
    kb.release_all()
    assert user32.keys() == ["+a", "-a"]


def test_dry_run_sends_nothing(user32):
    kb = inject.Keyboard(dry_run=True)
    kb.vk(inject.VK["a"])
    kb.text("x")
    m = inject.Mouse(dry_run=True)
    m.move(5, 5)
    assert user32.sent == []


def test_mouse(user32):
    m = inject.Mouse()
    m.move(0, 0)                                           # nothing to do
    m.move(3, -4)
    m.wheel(0)
    m.wheel(120)
    m.hwheel(-120)
    m.button("left", True)
    m.button("left", True)                                 # already down
    m.button("middle", True)
    m.release_all()
    ev = user32.mouse()
    assert ev[0] == (3, -4, 0, inject.MOUSEEVENTF_MOVE)
    assert ev[1] == (0, 0, 120, inject.MOUSEEVENTF_WHEEL)
    assert ev[2] == (0, 0, (-120) & 0xFFFFFFFF, inject.MOUSEEVENTF_HWHEEL)
    assert [e[3] for e in ev[3:5]] == [inject.MOUSEEVENTF_LEFTDOWN, inject.MOUSEEVENTF_MIDDLEDOWN]
    assert sorted(e[3] for e in ev[5:]) == sorted([inject.MOUSEEVENTF_LEFTUP, inject.MOUSEEVENTF_MIDDLEUP])
    assert m.down == set()


def test_follow_input_desktop_attaches_once_per_desktop(user32, monkeypatch):
    monkeypatch.setattr(inject, "follow_input_desktop", True)
    monkeypatch.setattr(inject, "_tls", types.SimpleNamespace())
    user32.desktops = ["Default", "Default", "Winlogon"]
    kb = inject.Keyboard()
    kb.vk(inject.VK["a"])                                  # attaches to Default
    kb.vk(inject.VK["a"], up=True)                         # same desktop: new handle closed again
    kb.vk(inject.VK["b"])                                  # sign-in screen: switches, old handle closed
    assert inject._tls.name == "Winlogon" and len(user32.closed) == 2


def test_failed_send_retries_once_after_reattaching(user32, monkeypatch):
    monkeypatch.setattr(inject, "follow_input_desktop", True)
    monkeypatch.setattr(inject, "_tls", types.SimpleNamespace())
    user32.send_results = [0]                              # e.g. a UAC prompt just opened
    inject.Keyboard().vk(inject.VK["a"])
    assert len(user32.sent) == 2


def test_attach_handles_failures(user32, monkeypatch):
    monkeypatch.setattr(inject, "_tls", types.SimpleNamespace())
    user32.open_fails = True
    inject._attach_input_desktop()
    user32.open_fails, user32.set_ok = False, False
    inject._attach_input_desktop()
    assert not hasattr(inject._tls, "handle") and len(user32.closed) == 1


def test_send_sas(monkeypatch):
    calls = []

    class FakeSas:
        class SendSAS:
            argtypes = restype = None

            def __new__(cls, as_user):
                calls.append(as_user)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: FakeSas if name == "sas.dll" else None)
    assert real_send_sas() is True and calls == [False]

    def missing(name):
        raise OSError("no sas.dll")
    monkeypatch.setattr(ctypes, "WinDLL", missing)
    assert real_send_sas() is False
