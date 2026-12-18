"""Shared fixtures. Hardware-free, and safe to run on a PC that has the real service installed:

- No real input is ever sent (user32 is replaced by a recorder), so nothing types on your screen.
- No system command runs (schtasks, msiexec, icacls, pnputil, PowerShell) and no driver is changed.
- The control channel uses a free port, so tests never talk to an installed background service.
- sas.dll (Ctrl+Alt+Del) is never loaded for real.
"""
import json
import os
import socket
import struct
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from chatpad360 import control, inject, install, winusb  # noqa: E402
from chatpad360.inject import VK  # noqa: E402

KEYMAP_FILE = os.path.join(ROOT, "chatpad360", "keymap.json")
VK_NAMES = {}
for _name, _code in VK.items():
    VK_NAMES.setdefault(_code, _name)


# ------------------------------------------------------------------------------------------- safety


class FakeUser32:
    """Records SendInput calls instead of injecting real input."""

    def __init__(self):
        self.sent = []               # lists of INPUT structures
        self.send_results = []       # queued return values for SendInput (default: all sent)
        self.desktops = ["Default"]  # names returned by successive OpenInputDesktop calls
        self.open_fails = False
        self.set_ok = True
        self.closed = []
        self._next = 100

    def SendInput(self, n, arr, size):
        self.sent.append([arr[i] for i in range(n)])
        return self.send_results.pop(0) if self.send_results else n

    def MapVirtualKeyW(self, code, kind):
        return code & 0xFF

    def OpenInputDesktop(self, *a):
        if self.open_fails:
            return 0
        self._next += 1
        return self._next

    def GetUserObjectInformationW(self, h, idx, buf, size, n):
        name = self.desktops.pop(0) if len(self.desktops) > 1 else self.desktops[0]
        import ctypes
        ctypes.memmove(buf, ctypes.create_unicode_buffer(name), (len(name) + 1) * 2)
        return 1

    def SetThreadDesktop(self, h):
        return self.set_ok

    def CloseDesktop(self, h):
        self.closed.append(h)
        return 1

    # helpers for assertions
    def keys(self):
        """Flattened ['+name', '-name', "'x"] from everything sent."""
        out = []
        for batch in self.sent:
            for inp in batch:
                if inp.type != inject.INPUT_KEYBOARD:
                    continue
                ki = inp.u.ki
                up = "-" if ki.dwFlags & inject.KEYEVENTF_KEYUP else "+"
                if ki.dwFlags & inject.KEYEVENTF_UNICODE:
                    if up == "+":
                        out.append("'" + chr(ki.wScan))
                else:
                    out.append(up + VK_NAMES.get(ki.wVk, hex(ki.wVk)))
        return out

    def mouse(self):
        return [(i.u.mi.dx, i.u.mi.dy, i.u.mi.mouseData, i.u.mi.dwFlags)
                for batch in self.sent for i in batch if i.type == inject.INPUT_MOUSE]


class Forbidden:
    """Stands in for a Windows DLL or module whose calls would change the system."""

    def __init__(self, what):
        self._what = what

    def __getattr__(self, name):
        raise AssertionError(f"test tried to call {self._what}.{name} for real")


class GuardedSetupApi:
    """Real setupapi for reading devices, but the calls that change a device are forbidden."""

    WRITES = {"SetupDiSetDeviceRegistryPropertyW", "SetupDiSetSelectedDriverW", "SetupDiSetDeviceInstallParamsW",
              "SetupDiBuildDriverInfoList", "SetupDiOpenDeviceInfoW", "SetupDiCreateDeviceInfoList"}

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in self.WRITES:
            raise AssertionError(f"test tried to call setupapi.{name} for real")
        return getattr(self._real, name)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def safety(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(inject, "user32", fake)
    monkeypatch.setattr(inject, "follow_input_desktop", False)
    monkeypatch.setattr(inject, "send_sas", lambda: (_ for _ in ()).throw(AssertionError("real send_sas called")))
    monkeypatch.setattr(control, "PORT", _free_port())

    def no_run(cmd, check=False):
        raise AssertionError(f"test tried to run {cmd!r} for real")

    monkeypatch.setattr(install, "_run", no_run)
    monkeypatch.setattr(install, "relaunch_elevated", lambda *a: (_ for _ in ()).throw(AssertionError("UAC prompt")))
    monkeypatch.setattr(winusb, "newdev", Forbidden("newdev"))
    monkeypatch.setattr(winusb, "k32", Forbidden("kernel32"))
    monkeypatch.setattr(winusb, "setupapi", GuardedSetupApi(winusb.setupapi))
    monkeypatch.setattr(winusb, "subprocess", Forbidden("subprocess"))
    saved = sys.stdout, sys.stderr
    yield fake
    sys.stdout, sys.stderr = saved


@pytest.fixture
def user32(safety):
    return safety


# ------------------------------------------------------------------------------------------- helpers


@pytest.fixture
def cfg():
    with open(KEYMAP_FILE, encoding="utf-8") as f:
        return json.load(f)


class FakeKB:
    """inject.Keyboard stand-in that records '+name' / '-name' / "'text"."""

    def __init__(self):
        self.out = []
        self.released_all = 0

    def vk(self, code, up=False):
        self.out.append(("-" if up else "+") + VK_NAMES.get(code, hex(code)))

    def text(self, s):
        self.out.append("'" + s)

    def release_all(self):
        self.released_all += 1


class FakeMouse:
    def __init__(self):
        self.moves, self.wheels, self.hwheels, self.btn = [0, 0], 0, 0, []
        self.released = 0

    def move(self, dx, dy):
        self.moves[0] += dx
        self.moves[1] += dy

    def wheel(self, a):
        self.wheels += a

    def hwheel(self, a):
        self.hwheels += a

    def button(self, n, p):
        self.btn.append((n, p))

    def release_all(self):
        self.released += 1


def pad_report(b2=0, b3=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0):
    """A 20-byte gamepad input report (00 14 ...)."""
    return bytes([0x00, 0x14, b2, b3, lt, rt]) + struct.pack("<hhhh", lx, ly, rx, ry) + bytes(6)


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def fast_time(real_sleep=time.sleep):
    """A stand-in for a module's `time` with sleeps shortened, so loops with long waits finish quickly."""
    return types.SimpleNamespace(sleep=lambda s: real_sleep(min(s, 0.005)), monotonic=time.monotonic,
                                 perf_counter=time.perf_counter, strftime=time.strftime, time=time.time)
