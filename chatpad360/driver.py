"""User-mode driver for a wired Xbox 360 controller with the Xbox 360 Chatpad attached.

Requires the controller to be on the WinUSB driver (tools/driver_swap.py winusb).
- Chatpad keys -> Windows keystrokes (SendInput), with Shift/Green/Orange layers and LEDs.
- Gamepad -> virtual Xbox 360 controller via ViGEmBus (vgamepad), rumble and player LED passed back.

    python -m chatpad360            run the driver
    python -m chatpad360 --learn    print chatpad keys instead of typing them
    python -m chatpad360 --raw      also print every raw USB packet
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import struct
import sys
import threading
import time

import libusb_package
import usb.core
import usb.util

VID, PID = 0x045E, 0x028E
EP_PAD_IN, EP_PAD_OUT, EP_CHAT_IN = 0x81, 0x01, 0x84

MOD_SHIFT, MOD_GREEN, MOD_ORANGE, MOD_PEOPLE = 0x01, 0x02, 0x04, 0x08
# Chatpad LED control values (bmRequestType 0x41, bRequest 0x00, wIndex 0x0002): (on, off)
LED = {"shift": (0x08, 0x00), "green": (0x09, 0x01), "orange": (0x0A, 0x02), "people": (0x0B, 0x03)}

HERE = os.path.dirname(os.path.abspath(__file__))


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# --------------------------------------------------------------------------- keyboard output

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]

KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
VK = {
    "enter": 0x0D, "backspace": 0x08, "tab": 0x09, "escape": 0x1B, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "delete": 0x2E, "insert": 0x2D,
    "comma": 0xBC, "period": 0xBE, "lwin": 0x5B, "shift": 0xA0, "ctrl": 0xA2, "alt": 0xA4,
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
EXTENDED = {0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x21, 0x22, 0x2E, 0x2D, 0x5B}


class Keyboard:
    def __init__(self, dry_run=False):
        self.dry = dry_run
        self.down = set()

    state = None

    def _send(self, *inputs):
        if self.dry:
            return
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def _paused(self):
        return self.state is not None and self.state.paused

    def vk(self, code, up=False):
        if not up and self._paused():
            return
        if up and code not in self.down:
            return
        flags = (KEYEVENTF_EXTENDEDKEY if code in EXTENDED else 0) | (KEYEVENTF_KEYUP if up else 0)
        scan = user32.MapVirtualKeyW(code, 0)
        self._send(INPUT(1, _U(ki=KEYBDINPUT(code, scan, flags, 0, 0))))
        (self.down.discard if up else self.down.add)(code)

    def text(self, s):
        if self._paused():
            return
        ins = []
        for unit in struct.unpack(f"<{len(s.encode('utf-16-le')) // 2}H", s.encode("utf-16-le")):
            ins.append(INPUT(1, _U(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0))))
            ins.append(INPUT(1, _U(ki=KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
        self._send(*ins)

    def release_all(self):
        for code in list(self.down):
            self.vk(code, up=True)


# --------------------------------------------------------------------------- chatpad logic

class Modifier:
    def __init__(self, name):
        self.name, self.held, self.latched, self.locked, self.used = name, False, False, False, False

    @property
    def active(self):
        return self.held or self.latched


class Chatpad:
    """Turns chatpad key packets into keystrokes."""

    def __init__(self, cfg, kb, set_led, learn=False):
        self.kb, self.set_led, self.learn = kb, set_led, learn
        self.codes = {int(k, 16): v for k, v in cfg["scancodes"].items()}
        self.base, self.green_map, self.orange_map = cfg["base"], cfg.get("green", {}), cfg.get("orange", {})
        self.people_vk = VK.get(cfg.get("people_key", "lwin"))
        o = cfg.get("options", {})
        self.repeat_delay = o.get("repeat_delay_ms", 500) / 1000
        self.repeat_interval = o.get("repeat_interval_ms", 35) / 1000
        self.tap_latches = o.get("tap_modifier_latches", True)
        self.double_tap_caps = o.get("double_tap_shift_caps_lock", True)
        self.mods = {n: Modifier(n) for n in ("shift", "green", "orange", "people")}
        self.prev_mods, self.prev_keys = 0, set()
        self.active = {}            # scancode -> release callback
        self.repeat = None          # (scancode, action, next_time)
        self.people_win_down = False
        self.leds = {}
        self.lock = threading.Lock()

    # -- packet entry point
    def packet(self, mod_byte, k1, k2):
        with self.lock:
            keys = {k for k in (k1, k2) if k}
            for bit, name in ((MOD_SHIFT, "shift"), (MOD_GREEN, "green"), (MOD_ORANGE, "orange"), (MOD_PEOPLE, "people")):
                if mod_byte & bit and not self.prev_mods & bit:
                    self._mod_press(name)
            for k in self.prev_keys - keys:
                self._key_release(k)
            for k in keys - self.prev_keys:
                self._key_press(k)
            for bit, name in ((MOD_SHIFT, "shift"), (MOD_GREEN, "green"), (MOD_ORANGE, "orange"), (MOD_PEOPLE, "people")):
                if self.prev_mods & bit and not mod_byte & bit:
                    self._mod_release(name)
            self.prev_mods, self.prev_keys = mod_byte, keys
            self._update_leds()

    def _mod_press(self, name):
        m = self.mods[name]
        m.held, m.used = True, False
        if self.learn:
            log(f"[learn] modifier {name} down")

    def _mod_release(self, name):
        m = self.mods[name]
        m.held = False
        if self.learn:
            log(f"[learn] modifier {name} up")
        if name == "people":
            if self.people_win_down:
                self.kb.vk(self.people_vk, up=True)
                self.people_win_down = False
            elif not m.used and self.people_vk and not self.learn:
                self.kb.vk(self.people_vk)
                self.kb.vk(self.people_vk, up=True)
            return
        if m.used or not self.tap_latches:
            return
        # A tap (press + release with no key in between).
        if name == "shift":
            if m.locked:
                m.locked = False
            elif m.latched:
                m.latched = False
                m.locked = self.double_tap_caps
            else:
                m.latched = True
        else:
            m.latched = not m.latched
            other = self.mods["orange" if name == "green" else "green"]
            if m.latched:
                other.latched = False

    def _resolve(self, name):
        """Returns ('vk', code, shift_needed) or ('text', str)."""
        shift, green, orange = self.mods["shift"], self.mods["green"], self.mods["orange"]
        layer = self.orange_map if orange.active else self.green_map if green.active else None
        if layer is not None and name in layer:
            v = layer[name]
            if v.startswith("vk:"):
                return ("vk", VK[v[3:]], shift.active)
            if shift.active or shift.locked:
                v = v.upper()
            return ("text", v)
        vk_name = self.base.get(name, name)
        shift_needed = shift.active or (shift.locked and len(vk_name) == 1 and vk_name.isalpha())
        return ("vk", VK[vk_name], shift_needed)

    def _key_press(self, code):
        name = self.codes.get(code)
        if name is None:
            log(f"unknown chatpad scancode 0x{code:02x} (add it to keymap.json)")
            return
        for m in self.mods.values():
            if m.held:
                m.used = True
        action = self._resolve(name)
        if self.learn:
            log(f"[learn] key {name!r} (0x{code:02x}) -> {action}")
        else:
            if self.mods["people"].held and self.people_vk and not self.people_win_down:
                self.kb.vk(self.people_vk)
                self.people_win_down = True
            self._emit_down(action)
            self.active[code] = action
            self.repeat = (code, action, time.monotonic() + self.repeat_delay)
        # One-shot modifiers are consumed by the key.
        for m in self.mods.values():
            m.latched = False

    def _emit_down(self, action, is_repeat=False):
        if action[0] == "text":
            self.kb.text(action[1])
            return
        _, code, shift = action
        if shift and not is_repeat:
            self.kb.vk(VK["shift"])
        self.kb.vk(code)

    def _key_release(self, code):
        action = self.active.pop(code, None)
        if self.repeat and self.repeat[0] == code:
            self.repeat = None
        if action and action[0] == "vk":
            self.kb.vk(action[1], up=True)
            if action[2]:
                self.kb.vk(VK["shift"], up=True)

    def tick(self):
        """Software key repeat (the chatpad has none); call often."""
        with self.lock:
            if self.repeat and time.monotonic() >= self.repeat[2]:
                code, action, _ = self.repeat
                self._emit_down(action, is_repeat=True)
                self.repeat = (code, action, time.monotonic() + self.repeat_interval)

    def _update_leds(self):
        want = {
            "shift": self.mods["shift"].active or self.mods["shift"].locked,
            "green": self.mods["green"].active,
            "orange": self.mods["orange"].active,
            "people": self.mods["people"].held,
        }
        for name, on in want.items():
            if self.leds.get(name) != on:
                self.leds[name] = on
                self.set_led(name, on)

    def reset(self):
        with self.lock:
            for code in list(self.active):
                self._key_release(code)
            if self.people_win_down:
                self.kb.vk(self.people_vk, up=True)
                self.people_win_down = False
            self.kb.release_all()
            self.prev_mods, self.prev_keys, self.repeat = 0, set(), None
            for m in self.mods.values():
                m.held = m.latched = m.locked = False
            self.leds = {}


# --------------------------------------------------------------------------- virtual gamepad

class VirtualPad:
    def __init__(self, controller):
        import vgamepad
        self.ctrl = controller
        self.pad = vgamepad.VX360Gamepad()
        self.pad.register_notification(callback_function=self._notify)
        self.last = None

    def _notify(self, client, target, large_motor, small_motor, led_number, user_data):
        self.ctrl.rumble(large_motor, small_motor)
        if 0 <= led_number <= 3:
            self.ctrl.player_led(led_number)

    def report(self, b):
        if b == self.last:
            return
        self.last = b
        r = self.pad.report
        r.wButtons = b[2] | (b[3] << 8)
        r.bLeftTrigger, r.bRightTrigger = b[4], b[5]
        r.sThumbLX, r.sThumbLY, r.sThumbRX, r.sThumbRY = struct.unpack_from("<hhhh", b, 6)
        self.pad.update()

    def close(self):
        try:
            self.pad.unregister_notification()
        except Exception:
            pass
        del self.pad


# --------------------------------------------------------------------------- USB device

class Controller:
    def __init__(self, dev, raw=False):
        self.dev, self.raw = dev, raw
        self.alive = True
        self.chatpad_attached = None
        self.need_init = threading.Event()
        self.io_lock = threading.Lock()
        dev.set_configuration()
        for i in (0, 2):
            usb.util.claim_interface(dev, i)

    def ctrl(self, rt, req, val, idx, data_or_len=None, fail_ok=False):
        try:
            with self.io_lock:
                return self.dev.ctrl_transfer(rt, req, val, idx, data_or_len, timeout=1000)
        except usb.core.USBError as e:
            if not fail_ok:
                raise
            if self.raw:
                log(f"ctrl {rt:02x} {req:02x} {val:04x} {idx:04x} failed (ok): {e}")

    def write_pad(self, data):
        try:
            self.dev.write(EP_PAD_OUT, bytes(data), timeout=500)
        except usb.core.USBError as e:
            log("gamepad write failed:", e)

    def rumble(self, large, small):
        self.write_pad([0x00, 0x08, 0x00, large, small, 0x00, 0x00, 0x00])

    def player_led(self, n):
        self.write_pad([0x01, 0x03, 0x06 + n])

    def init_chatpad(self):
        log("initialising chatpad")
        self.ctrl(0x40, 0xA9, 0xA30C, 0x4423, None, fail_ok=True)
        self.ctrl(0x40, 0xA9, 0x2344, 0x7F03, None, fail_ok=True)
        self.ctrl(0x40, 0xA9, 0x5839, 0x6832, None, fail_ok=True)
        self.ctrl(0xC0, 0xA1, 0x0000, 0xE416, 2)
        self.ctrl(0x40, 0xA1, 0x0000, 0xE416, bytes([0x09, 0x00]) if self.dev.bcdDevice == 0x114 else bytes([0x01, 0x02]))
        self.ctrl(0xC0, 0xA1, 0x0000, 0xE416, 2)
        time.sleep(1)
        self.ctrl(0x41, 0x00, 0x001F, 0x0002)
        time.sleep(1)
        self.ctrl(0x41, 0x00, 0x001E, 0x0002)
        self.ctrl(0x41, 0x00, 0x001B, 0x0002)  # backlight lights up on keypress

    def set_led(self, name, on):
        try:
            self.ctrl(0x41, 0x00, LED[name][0 if on else 1], 0x0002)
        except usb.core.USBError as e:
            log("led write failed:", e)

    def keepalive_loop(self):
        v = 0x1F
        while self.alive:
            if self.need_init.is_set():
                self.need_init.clear()
                try:
                    self.init_chatpad()
                except usb.core.USBError as e:
                    log("chatpad init failed:", e)
            time.sleep(1)
            try:
                self.ctrl(0x41, 0x00, v, 0x0002)
            except usb.core.USBError as e:
                if e.errno == 19 or "No such device" in str(e):
                    self.alive = False
            v ^= 0x01

    def read(self, ep):
        try:
            return bytes(self.dev.read(ep, 32, timeout=100))
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as e:
            if self.alive:  # errors after close() are expected
                log(f"read 0x{ep:02x} failed: {e}")
            self.alive = False
            return None

    def close(self):
        self.alive = False
        try:
            for name in LED:
                self.set_led(name, False)
            self.rumble(0, 0)
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass


def pad_loop(c, vpad):
    while c.alive:
        b = c.read(EP_PAD_IN)
        if not b:
            continue
        if c.raw:
            log("PAD ", b.hex(" "))
        if b[0] == 0x00 and len(b) >= 14:
            if vpad:
                vpad.report(b)
        elif b[0] == 0x08 and len(b) >= 3:
            attached = bool(b[2] & 0x01)
            if attached != c.chatpad_attached:
                log("chatpad", "attached" if attached else "detached", f"(status 0x{b[2]:02x})")
                if attached and c.chatpad_attached is False:
                    c.need_init.set()
                c.chatpad_attached = attached


def chat_loop(c, chatpad):
    while c.alive:
        chatpad.tick()
        b = c.read(EP_CHAT_IN)
        if not b:
            continue
        if c.raw:
            log("CHAT", b.hex(" "))
        if len(b) >= 4 and b[0] == 0x00:
            chatpad.packet(b[1], b[2], b[3])


class State:
    """Shared between the driver loop and a UI (tray)."""

    def __init__(self):
        self.stop = threading.Event()
        self.reload = threading.Event()
        self.status = "starting"
        self.on_status = None
        self.paused = False      # chatpad typing paused (gamepad keeps working)

    def set_status(self, s):
        self.status = s
        if self.on_status:
            self.on_status(s)


def run(args, state=None):
    state = state or State()
    waiting_logged = False
    while not state.stop.is_set():
        with open(args.keymap, encoding="utf-8") as f:
            cfg = json.load(f)
        kb = Keyboard(dry_run=args.learn)
        kb.state = state
        use_pad = cfg.get("options", {}).get("virtual_gamepad", True) and not args.no_gamepad
        dev = libusb_package.find(idVendor=VID, idProduct=PID)
        c = None
        try:
            if dev is None:
                raise usb.core.USBError("not connected")
            c = Controller(dev, raw=args.raw)
        except (usb.core.USBError, NotImplementedError) as e:
            if not waiting_logged:
                log(f"waiting for controller ({e}) - is it plugged in and on the WinUSB driver?")
                state.set_status("waiting for controller")
                waiting_logged = True
            state.stop.wait(2)
            continue
        waiting_logged = False
        log(f"controller connected (bcdDevice 0x{dev.bcdDevice:04x})")
        vpad = None
        if use_pad:
            try:
                vpad = VirtualPad(c)
                log("virtual Xbox 360 gamepad created")
            except Exception as e:
                log("virtual gamepad unavailable (is ViGEmBus installed?):", e)
        chatpad = Chatpad(cfg, kb, c.set_led, learn=args.learn)
        c.player_led(0)
        c.init_chatpad()
        threads = [threading.Thread(target=f, args=a, daemon=True) for f, a in
                   ((c.keepalive_loop, ()), (pad_loop, (c, vpad)), (chat_loop, (c, chatpad)))]
        for t in threads:
            t.start()
        log("ready" + (" (learn mode: keys are printed, not typed)" if args.learn else ""))
        state.set_status("connected" + ("" if vpad or not use_pad else ", no virtual gamepad"))
        state.reload.clear()
        try:
            while c.alive and not state.stop.is_set() and not state.reload.is_set():
                time.sleep(0.2)
        finally:
            c.alive = False
            for t in threads:
                t.join(timeout=2)
            chatpad.reset()
            c.close()
            if vpad:
                vpad.close()
        if state.reload.is_set():
            log("reloading keymap")
        else:
            log("controller disconnected")
            state.set_status("disconnected")
        state.stop.wait(1)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--learn", action="store_true", help="print chatpad keys instead of typing them")
    p.add_argument("--raw", action="store_true", help="print raw USB packets")
    p.add_argument("--no-gamepad", action="store_true", help="don't create the virtual Xbox 360 controller")
    p.add_argument("--keymap", default=os.path.join(HERE, "keymap.json"))
    args = p.parse_args()
    try:
        run(args)
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
