"""Chatpad key logic: turns raw chatpad key packets into keystrokes.

A chatpad key packet is 5 bytes: 00 MODIFIERS KEY1 KEY2 00
  MODIFIERS bits: 0x01 Shift, 0x02 Green, 0x04 Orange, 0x08 People
  KEY1/KEY2:      up to two keys held at once (0 = none)
"""
import threading
import time

from .inject import VK
from .log import log

MOD_SHIFT, MOD_GREEN, MOD_ORANGE, MOD_PEOPLE = 0x01, 0x02, 0x04, 0x08
MOD_NAMES = ((MOD_SHIFT, "shift"), (MOD_GREEN, "green"), (MOD_ORANGE, "orange"), (MOD_PEOPLE, "people"))
COMBO_MOUSE = MOD_GREEN | MOD_ORANGE   # hold Green + Orange together: toggle mouse mode


def _upper(s):
    """Shifted version of a symbol, but only if it stays one character of the same kind:
    'ß'.upper() is 'SS' and 'µ'.upper() is a Greek capital Mu, so those are kept as they are."""
    up = s.upper()
    return up if len(up) == len(s) and up.lower() == s else s


class Modifier:
    def __init__(self, name):
        self.name, self.held, self.latched, self.locked, self.used = name, False, False, False, False

    @property
    def active(self):
        return self.held or self.latched


class Chatpad:
    def __init__(self, cfg, kb, set_led, learn=False, on_combo=None):
        self.kb, self.set_led, self.learn = kb, set_led, learn
        self.on_combo = on_combo     # called when Green + Orange are held together
        self.codes = {int(k, 16): v for k, v in cfg["scancodes"].items()}
        self.base, self.green_map, self.orange_map = cfg["base"], cfg.get("green", {}), cfg.get("orange", {})
        self.people_vk = VK.get(cfg.get("people_key", "lwin"))
        o = cfg.get("options", {})
        self.repeat_delay = o.get("repeat_delay_ms", 500) / 1000
        self.repeat_interval = o.get("repeat_interval_ms", 35) / 1000
        self.tap_latches = o.get("tap_modifier_latches", True)
        self.double_tap_caps = o.get("double_tap_shift_caps_lock", True)
        self.mods = {n: Modifier(n) for _, n in MOD_NAMES}
        self.prev_mods, self.prev_keys = 0, set()
        self.active = {}            # scancode -> action that was pressed
        self.repeat = None          # (scancode, action, next_time)
        self.people_win_down = False
        self.leds = {}
        self.bad_names = set()      # keymap entries that name a key that doesn't exist (logged once)
        self.lock = threading.Lock()

    # -- packet entry point
    def packet(self, mod_byte, k1, k2):
        with self.lock:
            keys = {k for k in (k1, k2) if k}
            for bit, name in MOD_NAMES:
                if mod_byte & bit and not self.prev_mods & bit:
                    self._mod_press(name)
            if mod_byte & COMBO_MOUSE == COMBO_MOUSE and self.prev_mods & COMBO_MOUSE != COMBO_MOUSE:
                self._combo()
            for k in self.prev_keys - keys:
                self._key_release(k)
            for k in keys - self.prev_keys:
                self._key_press(k)
            for bit, name in MOD_NAMES:
                if self.prev_mods & bit and not mod_byte & bit:
                    self._mod_release(name)
            self.prev_mods, self.prev_keys = mod_byte, keys
            self._update_leds()

    def _combo(self):
        # The combo is not a "tap" of either key: don't latch them on release.
        for name in ("green", "orange"):
            self.mods[name].used = True
            self.mods[name].latched = False
        if self.learn:
            log("[learn] Green + Orange combo")
        if self.on_combo:
            self.on_combo()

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

    def _vk(self, vk_name):
        code = VK.get(vk_name)
        if code is None and vk_name not in self.bad_names:
            self.bad_names.add(vk_name)
            log(f"keymap: unknown key name {vk_name!r} (ignored; fix it in keymap.json)")
        return code

    def _resolve(self, name):
        """Returns ('vk', code, shift_needed), ('text', str), or None if the keymap entry is invalid."""
        shift, green, orange = self.mods["shift"], self.mods["green"], self.mods["orange"]
        layer = self.orange_map if orange.active else self.green_map if green.active else None
        if layer is not None and name in layer:
            v = str(layer[name])
            if v.startswith("vk:"):
                code = self._vk(v[3:])
                return ("vk", code, shift.active) if code is not None else None
            if shift.active or shift.locked:
                v = _upper(v)
            return ("text", v)
        vk_name = self.base.get(name, name)
        code = self._vk(vk_name)
        if code is None:
            return None
        shift_needed = shift.active or (shift.locked and len(vk_name) == 1 and vk_name.isalpha())
        return ("vk", code, shift_needed)

    def _key_press(self, code):
        name = self.codes.get(code)
        if name is None:
            log(f"unknown chatpad scancode 0x{code:02x} (add it to keymap.json)")
            return
        for m in self.mods.values():
            if m.held:
                m.used = True
        action = self._resolve(name)
        if action is None:
            return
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
