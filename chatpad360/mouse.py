"""Mouse mode: the gamepad drives the Windows mouse pointer.

  Left stick  -> move the pointer
  Right stick -> scroll (up/down and left/right)
  RB          -> left click
  LB          -> right click
"""
import threading
import time

# Gamepad report byte 3 bits
BTN_LB, BTN_RB = 0x01, 0x02

DEFAULTS = {
    "pointer_speed": 1600,   # pixels per second at full stick
    "scroll_speed": 1500,    # wheel units per second at full stick (120 = one notch)
    "deadzone": 7000,        # stick values below this (of 32767) are ignored
    "curve": 2.0,            # >1 = finer control near the centre
    "smooth_scroll": False,  # True = send partial wheel steps (not every app supports this)
}


class MouseMode:
    def __init__(self, mouse, options=None):
        o = {**DEFAULTS, **(options or {})}
        self.mouse = mouse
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

    def report(self, b):
        """Feed a 20-byte gamepad report (only while enabled)."""
        import struct
        lx, ly, rx, ry = struct.unpack_from("<hhhh", b, 6)
        with self.lock:
            self.sticks = (lx, ly, rx, ry)
            self.mouse.button("left", bool(b[3] & BTN_RB))
            self.mouse.button("right", bool(b[3] & BTN_LB))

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
