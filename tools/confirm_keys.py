"""Guided check: press each chatpad key when asked; compares the hardware codes with keymap.json.

    python tools/confirm_keys.py            all keys
    python tools/confirm_keys.py q w e      only these keys
Results are saved to tools/confirm_results.json.
"""
import json
import os
import queue
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import libusb_package  # noqa: E402
from chatpad360.driver import EP_CHAT_IN, HERE, PID, VID, Controller  # noqa: E402

ORDER = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
         "q", "w", "e", "r", "t", "y", "u", "i", "o", "p",
         "a", "s", "d", "f", "g", "h", "j", "k", "l", "comma",
         "z", "x", "c", "v", "b", "n", "m", "period", "enter",
         "backspace", "left", "space", "right"]
MODS = {"shift": 0x01, "green": 0x02, "orange": 0x04, "people": 0x08}

cfg = json.load(open(os.path.join(HERE, "keymap.json"), encoding="utf-8"))
expected = {v: int(k, 16) for k, v in cfg["scancodes"].items()}
wanted = sys.argv[1:] or ORDER + list(MODS)

dev = libusb_package.find(idVendor=VID, idProduct=PID)
if dev is None:
    sys.exit("controller not found (is it on WinUSB and is the tray driver closed?)")
c = Controller(dev)
c.init_chatpad()
threading.Thread(target=c.keepalive_loop, daemon=True).start()
q = queue.Queue()


def reader():
    while c.alive:
        b = c.read(EP_CHAT_IN)
        if b and len(b) >= 4 and b[0] == 0x00:
            q.put((b[1], b[2], b[3]))


threading.Thread(target=reader, daemon=True).start()


def wait_press():
    while True:
        m, k1, k2 = q.get()
        if m or k1 or k2:
            return m, k1, k2


def wait_release():
    while True:
        m, k1, k2 = q.get()
        if not (m or k1 or k2):
            return


results, bad = {}, []
print("Press each key when asked (press it on its own, then let go). Ctrl+C to stop.\n")
try:
    for name in wanted:
        print(f"  press [{name.upper()}] ... ", end="", flush=True)
        m, k1, k2 = wait_press()
        wait_release()
        if name in MODS:
            ok = m == MODS[name] and not k1
            got = f"modifier 0x{m:02x}" + (f" + key 0x{k1:02x}" if k1 else "")
        else:
            ok = k1 == expected.get(name) and not m
            got = f"key 0x{k1:02x}" + (f" (modifier 0x{m:02x})" if m else "")
        results[name] = {"modifier": m, "code1": k1, "code2": k2}
        print(("ok    " if ok else "MISMATCH ") + got)
        if not ok:
            bad.append(name)
        time.sleep(0.05)
except KeyboardInterrupt:
    print("\nstopped")
finally:
    c.close()

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "confirm_results.json")
json.dump(results, open(out, "w"), indent=1)
print(f"\n{len(results) - len(bad)}/{len(results)} keys matched keymap.json; mismatches: {bad or 'none'}\nsaved {out}")
