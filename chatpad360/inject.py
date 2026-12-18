"""Keyboard and mouse injection with SendInput.

When running as SYSTEM (service mode) the calling thread is first attached to the current
*input desktop*, so keystrokes also reach the Windows sign-in screen, the lock screen and
UAC prompts (those live on the secure "Winlogon" desktop, not the normal "Default" one).
"""
import ctypes
import ctypes.wintypes as wt
import struct
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.OpenInputDesktop.restype = wt.HANDLE
user32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
user32.SetThreadDesktop.argtypes = [wt.HANDLE]
user32.CloseDesktop.argtypes = [wt.HANDLE]
user32.GetUserObjectInformationW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]

KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x1, 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x20, 0x40
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x800, 0x1000

VK = {
    "enter": 0x0D, "backspace": 0x08, "tab": 0x09, "escape": 0x1B, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "delete": 0x2E, "insert": 0x2D,
    "comma": 0xBC, "period": 0xBE, "lwin": 0x5B, "shift": 0xA0, "ctrl": 0xA2, "alt": 0xA4,
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
    "win": 0x5B,   # alias for lwin, for combos like "win+tab"
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
EXTENDED = {0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x21, 0x22, 0x2E, 0x2D, 0x5B}

# Set by the worker (service mode): attach each sending thread to the input desktop.
follow_input_desktop = False
_tls = threading.local()
MAXIMUM_ALLOWED = 0x02000000
UOI_NAME = 2


def _desktop_name(h):
    buf = ctypes.create_unicode_buffer(64)
    n = wt.DWORD()
    user32.GetUserObjectInformationW(h, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(n))
    return buf.value


def _attach_input_desktop():
    h = user32.OpenInputDesktop(0, False, MAXIMUM_ALLOWED)
    if not h:
        return
    name = _desktop_name(h)
    if getattr(_tls, "name", None) == name:
        user32.CloseDesktop(h)
        return
    if user32.SetThreadDesktop(h):
        old = getattr(_tls, "handle", None)
        _tls.handle, _tls.name = h, name
        if old:
            user32.CloseDesktop(old)
    else:
        user32.CloseDesktop(h)


def send(*inputs):
    if follow_input_desktop:
        _attach_input_desktop()
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs) and follow_input_desktop:
        # The input desktop may have just changed (e.g. a UAC prompt opened): retry once.
        _tls.name = None
        _attach_input_desktop()
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


class Keyboard:
    """Sends keys; remembers what is held so everything can be released safely."""

    def __init__(self, dry_run=False, state=None):
        self.dry = dry_run
        self.state = state       # driver.State, for "typing paused"
        self.down = set()

    def _paused(self):
        return self.state is not None and self.state.paused

    def vk(self, code, up=False):
        if not up and self._paused():
            return
        if up and code not in self.down:
            return
        flags = (KEYEVENTF_EXTENDEDKEY if code in EXTENDED else 0) | (KEYEVENTF_KEYUP if up else 0)
        scan = user32.MapVirtualKeyW(code, 0)
        if not self.dry:
            send(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(code, scan, flags, 0, 0))))
        (self.down.discard if up else self.down.add)(code)

    def text(self, s):
        if self._paused() or self.dry:
            return
        ins = []
        raw = s.encode("utf-16-le")
        for unit in struct.unpack(f"<{len(raw) // 2}H", raw):
            ins.append(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0))))
            ins.append(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
        send(*ins)

    def release_all(self):
        for code in list(self.down):
            self.vk(code, up=True)


class Mouse:
    BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP), "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
               "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}

    def __init__(self, dry_run=False):
        self.dry = dry_run
        self.down = set()

    def _mi(self, dx=0, dy=0, data=0, flags=0):
        if not self.dry:
            send(INPUT(INPUT_MOUSE, _U(mi=MOUSEINPUT(dx, dy, ctypes.c_uint32(data).value, flags, 0, 0))))

    def move(self, dx, dy):
        if dx or dy:
            self._mi(dx, dy, 0, MOUSEEVENTF_MOVE)

    def wheel(self, amount):
        """Vertical scroll; 120 = one notch, positive = up."""
        if amount:
            self._mi(data=amount, flags=MOUSEEVENTF_WHEEL)

    def hwheel(self, amount):
        """Horizontal scroll; positive = right."""
        if amount:
            self._mi(data=amount, flags=MOUSEEVENTF_HWHEEL)

    def button(self, name, pressed):
        if pressed == (name in self.down):
            return
        down_flag, up_flag = self.BUTTONS[name]
        self._mi(flags=down_flag if pressed else up_flag)
        (self.down.add if pressed else self.down.discard)(name)

    def release_all(self):
        for name in list(self.down):
            self.button(name, False)


def send_sas():
    """Ctrl+Alt+Del. Windows ignores a faked Ctrl+Alt+Del, so this uses SendSAS (sas.dll). That only works
    from a SYSTEM process with the SoftwareSASGeneration policy allowing services (the installer sets it).
    Returns True if the call was made."""
    try:
        sas = ctypes.WinDLL("sas.dll")
    except OSError:
        return False
    sas.SendSAS.argtypes = [wt.BOOL]
    sas.SendSAS.restype = None
    sas.SendSAS(False)
    return True
