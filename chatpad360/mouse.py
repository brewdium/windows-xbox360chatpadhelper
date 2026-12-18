"""Mouse mode: the gamepad drives the Windows mouse pointer.

  Left stick  -> move the pointer
  Right stick -> scroll (up/down and left/right)
  RB          -> left click
  LB          -> right click
  Other buttons -> keyboard keys or key combos like "win+tab" (see "buttons" below; editable in
                   keymap.json under mouse.buttons). The triggers count as pressed when pulled past halfway.
"""
import threading
import time

from .log import log

# Gamepad report byte 3 bits
BTN_LB, BTN_RB = 0x01, 0x02

# Button name -> (report byte, bit). Same layout as XInput wButtons.
BUTTON_BITS = {
    "dpad_up": (2, 0x01), "dpad_down": (2, 0x02), "dpad_left": (2, 0x04), "dpad_right": (2, 0x08),
    "start": (2, 0x10), "back": (2, 0x20), "left_stick": (2, 0x40), "right_stick": (2, 0x80),
    "guide": (3, 0x04), "a": (3, 0x10), "b": (3, 0x20), "x": (3, 0x40), "y": (3, 0x80),
    "left_trigger": (4, 0), "right_trigger": (5, 0),     # bit 0 = analog (0-255)
}
TRIGGER_PRESS, TRIGGER_RELEASE = 128, 64   # hysteresis so a half-pulled trigger doesn't flicker
# Held, not repeated (modifiers).
NO_REPEAT = {"ctrl", "alt", "shift", "lwin", "win"}
SAS = "ctrl+alt+delete"
# Button values that click the mouse instead of pressing a key.
CLICKS = {"left_click": "left", "right_click": "right", "middle_click": "middle"}

DEFAULTS = {
    "pointer_speed": 1600,   # pixels per second at full stick
    "scroll_speed": 1500,    # wheel units per second at full stick (120 = one notch)
    "deadzone": 7000,        # stick values below this (of 32767) are ignored
    "curve": 2.0,            # >1 = finer control near the centre
    "smooth_scroll": False,  # True = send partial wheel steps (not every app supports this)
    "buttons": {
        "a": "enter", "x": "ctrl", "y": "alt", "b": "escape", "back": "tab", "start": SAS, "right_stick": "middle_click",
        "left_stick": "win+tab", "left_trigger": "win+d",
        "dpad_up": "up", "dpad_down": "down", "dpad_left": "left", "dpad_right": "right",
    },
    "repeat_delay_ms": 500,
    "repeat_interval_ms": 35,
}


class MouseMode:
    def __init__(self, mouse, options=None, keyboard=None, vk_table=None, on_sas=None):
        """keyboard: inject.Keyboard-like (vk(code, up=False), release_all()); vk_table: key name -> VK code;
        on_sas: called when a button mapped to ctrl+alt+delete is pressed."""
        o = {**DEFAULTS, **(options or {})}
        self.mouse, self.kb, self.on_sas = mouse, keyboard, on_sas
        vk_table = vk_table or {}
        self.buttons = {}        # name -> (byte, bit, action, key name); action = SAS, a click name, or a tuple of VK codes
        for name, key in (o.get("buttons") or {}).items():
            key = str(key).lower().replace(" ", "")
            if name not in BUTTON_BITS:
                log(f"keymap: unknown controller button {name!r} in mouse.buttons (ignored)")
                continue
            if key == SAS or key in CLICKS:
                self.buttons[name] = (*BUTTON_BITS[name], key, key)
            elif key and all(k in vk_table for k in key.split("+")):
                self.buttons[name] = (*BUTTON_BITS[name], tuple(vk_table[k] for k in key.split("+")), key)
            elif vk_table:
                log(f"keymap: mouse.buttons {name!r}: unknown key {key!r} (ignored)")
        self.held = set()        # button names currently down
        self.repeat = None       # (vk code, next time); only single non-modifier keys repeat
        self.repeat_delay = o["repeat_delay_ms"] / 1000
        self.repeat_interval = o["repeat_interval_ms"] / 1000
        self.speed, self.scroll_speed = o["pointer_speed"], o["scroll_speed"]
        self.deadzone, self.curve = o["deadzone"], o["curve"]
        self.smooth_scroll = o["smooth_scroll"]
        self.sticks = (0, 0, 0, 0)
        self.acc = [0.0, 0.0, 0.0, 0.0]    # fractional leftovers: dx, dy, wheel, hwheel
        self.enabled = False
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def set_enabled(self, on):
        with self.lock:
            self.enabled = on
            self.sticks = (0, 0, 0, 0)
            self.acc = [0.0, 0.0, 0.0, 0.0]
            if not on:
                self.mouse.release_all()
                self._release_keys()

    def _release_keys(self):
        self.held.clear()
        self.repeat = None
        if self.kb:
            self.kb.release_all()

    def report(self, b):
        """Feed a 20-byte gamepad report (only while enabled)."""
        import struct
        lx, ly, rx, ry = struct.unpack_from("<hhhh", b, 6)
        with self.lock:
            if not self.enabled:
                return
            self.sticks = (lx, ly, rx, ry)
            self.mouse.button("left", bool(b[3] & BTN_RB))
            self.mouse.button("right", bool(b[3] & BTN_LB))
            for name, (byte, bit, code, key) in self.buttons.items():
                if bit:
                    down = bool(b[byte] & bit)
                else:
                    down = b[byte] >= (TRIGGER_RELEASE if name in self.held else TRIGGER_PRESS)
                if down == (name in self.held):
                    continue
                (self.held.add if down else self.held.discard)(name)
                if code == SAS:
                    if down and self.on_sas:
                        threading.Thread(target=self.on_sas, daemon=True).start()
                    continue
                if code in CLICKS:
                    self.mouse.button(CLICKS[code], down)
                    continue
                if not self.kb:
                    continue
                for vk in (code if down else reversed(code)):   # combos: press in order, release in reverse
                    self.kb.vk(vk, up=not down)
                if down and len(code) == 1 and key not in NO_REPEAT:
                    self.repeat = (code[0], time.monotonic() + self.repeat_delay)
                elif not down and self.repeat and self.repeat[0] in code:
                    self.repeat = None

    def _shape(self, v):
        """Stick value -> -1.0..1.0 with deadzone and response curve."""
        a = abs(v)
        if a <= self.deadzone:
            return 0.0
        x = min(1.0, (a - self.deadzone) / (32767 - self.deadzone)) ** self.curve
        return x if v > 0 else -x

    def _loop(self):
        last = time.perf_counter()
        while not self.stop.is_set():
            time.sleep(0.008)
            now = time.perf_counter()
            dt, last = min(now - last, 0.05), now
            with self.lock:
                if not self.enabled:
                    continue
                if self.repeat and self.kb and time.monotonic() >= self.repeat[1]:
                    self.kb.vk(self.repeat[0])   # key down again = auto-repeat
                    self.repeat = (self.repeat[0], time.monotonic() + self.repeat_interval)
                lx, ly, rx, ry = (self._shape(v) for v in self.sticks)
                # Stick up is positive Y, but screen Y grows downwards.
                wanted = (lx * self.speed * dt, -ly * self.speed * dt, ry * self.scroll_speed * dt, rx * self.scroll_speed * dt)
                out = []
                for i, w in enumerate(wanted):
                    self.acc[i] += w
                    step = 120 if i >= 2 and not self.smooth_scroll else 1
                    n = int(self.acc[i] / step) * step
                    self.acc[i] -= n
                    out.append(n)
                self.mouse.move(out[0], out[1])
                self.mouse.wheel(out[2])
                self.mouse.hwheel(out[3])

    def close(self):
        self.stop.set()
        self.set_enabled(False)
