"""Logic tests for the chatpad state machine using fake packets (no hardware needed)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from chatpad360.chatpad import Chatpad
from chatpad360.inject import VK

class FakeKB:
    def __init__(self): self.out = []
    def vk(self, code, up=False):
        name = next((k for k, v in VK.items() if v == code), hex(code))
        self.out.append(("-" if up else "+") + name)
    def text(self, s): self.out.append("'" + s)
    def release_all(self): pass

cfg = json.load(open(os.path.join(os.path.dirname(__file__), "..", "chatpad360", "keymap.json"), encoding="utf-8"))
def mk():
    kb, leds = FakeKB(), []
    return Chatpad(cfg, kb, lambda n, on: leds.append((n, on))), kb, leds

def tap(cp, key, mods=0):
    cp.packet(mods, key, 0); cp.packet(mods, 0, 0)

Q, A, LEFT, SPACE = 0x27, 0x37, 0x55, 0x54
# plain key
cp, kb, _ = mk(); tap(cp, Q); assert kb.out == ["+q", "-q"], kb.out
# shift held
cp, kb, leds = mk(); cp.packet(1, 0, 0); tap(cp, Q, 1); cp.packet(0, 0, 0)
assert kb.out == ["+shift", "+q", "-q", "-shift"], kb.out
assert leds[0] == ("shift", True) and leds[-1] == ("shift", False), leds
# shift tap = one-shot
cp, kb, _ = mk(); cp.packet(1, 0, 0); cp.packet(0, 0, 0); tap(cp, Q); tap(cp, Q)
assert kb.out == ["+shift", "+q", "-q", "-shift", "+q", "-q"], kb.out
# shift double tap = caps lock (letters only), tap again = off
cp, kb, _ = mk()
for _ in range(2): cp.packet(1, 0, 0); cp.packet(0, 0, 0)
tap(cp, Q); tap(cp, 0x17); tap(cp, Q)
assert kb.out == ["+shift", "+q", "-q", "-shift", "+1", "-1", "+shift", "+q", "-q", "-shift"], kb.out
cp.packet(1, 0, 0); cp.packet(0, 0, 0); kb.out.clear(); tap(cp, Q); assert kb.out == ["+q", "-q"], kb.out
# green held -> symbol, orange held -> symbol, orange+shift -> upper
cp, kb, _ = mk(); cp.packet(2, 0, 0); tap(cp, Q, 2); cp.packet(0, 0, 0); assert kb.out == ["'!"], kb.out
cp, kb, _ = mk(); cp.packet(4, 0, 0); tap(cp, 0x41, 4); cp.packet(0, 0, 0); assert kb.out == ["'ñ"], kb.out
cp, kb, _ = mk(); cp.packet(5, 0, 0); tap(cp, 0x41, 5); cp.packet(0, 0, 0); assert kb.out == ["'Ñ"], kb.out
# green tap = one-shot
cp, kb, _ = mk(); cp.packet(2, 0, 0); cp.packet(0, 0, 0); tap(cp, Q); tap(cp, Q); assert kb.out == ["'!", "+q", "-q"], kb.out
# green + left = home (vk layer)
cp, kb, _ = mk(); cp.packet(2, 0, 0); tap(cp, LEFT, 2); cp.packet(0, 0, 0); assert kb.out == ["+home", "-home"], kb.out
# people tap = Win, people + key = Win+key
cp, kb, _ = mk(); cp.packet(8, 0, 0); cp.packet(0, 0, 0); assert kb.out == ["+lwin", "-lwin"], kb.out
cp, kb, _ = mk(); cp.packet(8, 0, 0); tap(cp, 0x35, 8); cp.packet(0, 0, 0); assert kb.out == ["+lwin", "+d", "-d", "-lwin"], kb.out
# two keys at once (rollover)
cp, kb, _ = mk(); cp.packet(0, Q, 0); cp.packet(0, Q, A); cp.packet(0, A, 0); cp.packet(0, 0, 0)
assert kb.out == ["+q", "+a", "-q", "-a"], kb.out
# repeat
import time
cp, kb, _ = mk(); cp.repeat_delay = 0; cp.repeat_interval = 0; cp.packet(0, SPACE, 0); cp.tick(); cp.tick(); cp.packet(0, 0, 0)
assert kb.out == ["+space", "+space", "+space", "-space"], kb.out
# Green + Orange together toggles mouse mode and does not latch either key
combos = []
cp, kb, leds = mk(); cp.on_combo = lambda: combos.append(1)
cp.packet(2, 0, 0); cp.packet(6, 0, 0); cp.packet(4, 0, 0); cp.packet(0, 0, 0); tap(cp, Q)
assert combos == [1] and kb.out == ["+q", "-q"], (combos, kb.out)
assert not cp.mods["green"].latched and not cp.mods["orange"].latched
# both at once in one packet
combos.clear(); cp.packet(6, 0, 0); cp.packet(0, 0, 0); assert combos == [1]

# Mouse mode: sticks -> pointer/scroll, RB/LB -> left/right click
import struct
from chatpad360.mouse import MouseMode
class FakeMouse:
    def __init__(self): self.moves, self.wheels, self.hwheels, self.btn = [0, 0], 0, 0, []
    def move(self, dx, dy): self.moves[0] += dx; self.moves[1] += dy
    def wheel(self, a): self.wheels += a
    def hwheel(self, a): self.hwheels += a
    def button(self, n, p): self.btn.append((n, p))
    def release_all(self): self.btn.append(("release", False))
def report(lx=0, ly=0, rx=0, ry=0, b3=0):
    return bytes([0, 0x14, 0, b3, 0, 0]) + struct.pack("<hhhh", lx, ly, rx, ry) + bytes(6)
fm = FakeMouse(); mm = MouseMode(fm)
mm.report(report(lx=32767, ly=32767))          # ignored until enabled? report always updates sticks
mm.set_enabled(True)
mm.report(report(lx=32767, ly=32767, ry=32767, rx=-32767, b3=0x02))
time.sleep(0.3)
mm.report(report(b3=0x01)); time.sleep(0.05)
mm.close()
assert fm.moves[0] > 200 and fm.moves[1] < -200, fm.moves        # right and up
assert fm.wheels >= 240 and fm.wheels % 120 == 0, fm.wheels      # scroll up, whole notches
assert fm.hwheels <= -240, fm.hwheels                            # scroll left
assert ("left", True) in fm.btn and ("left", False) in fm.btn and ("right", True) in fm.btn, fm.btn
small = MouseMode(FakeMouse()); assert small._shape(5000) == 0.0 and 0 < small._shape(20000) < 1; small.close()

# Control commands
from chatpad360.driver import State
from chatpad360.control import handle_command
st = State()
assert handle_command(st, "mode toggle")["mode"] == "mouse"
assert handle_command(st, "mode gamepad")["mode"] == "gamepad"
assert handle_command(st, "pause")["paused"] is True and handle_command(st, "resume")["paused"] is False
assert "error" in handle_command(st, "rm -rf")
print("all tests passed")
