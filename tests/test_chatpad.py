"""Logic tests for the chatpad state machine using fake packets (no hardware needed)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from chatpad360.driver import Chatpad, VK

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
print("all chatpad logic tests passed")
