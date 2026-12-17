"""Guided key check: asks you to press each chatpad key and compares the codes with the keymap."""
import json
import os
import queue
import threading
import time

from .driver import EP_CHAT_IN, Controller, find_device, load_keymap
from .paths import USER_LOG_DIR

ORDER = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
         "q", "w", "e", "r", "t", "y", "u", "i", "o", "p",
         "a", "s", "d", "f", "g", "h", "j", "k", "l", "comma",
         "z", "x", "c", "v", "b", "n", "m", "period", "enter",
         "backspace", "left", "space", "right"]
MODS = {"shift": 0x01, "green": 0x02, "orange": 0x04, "people": 0x08}


def main(keys=None):
    cfg = load_keymap()
    expected = {v: int(k, 16) for k, v in cfg["scancodes"].items()}
    wanted = keys or ORDER + list(MODS)
    dev = find_device()
    if dev is None:
        print("Controller not found. Is it plugged in and on WinUSB? (chatpad360 driver status)")
        return 1
    try:
        c = Controller(dev)
    except Exception as e:
        print(f"Can't open the controller ({e}).\nIf the background service is running, stop it first: chatpad360 stop")
        return 1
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
    print("Press each key when asked (on its own, then let go). Ctrl+C to stop.\n")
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

    os.makedirs(USER_LOG_DIR, exist_ok=True)
    out = os.path.join(USER_LOG_DIR, "confirm_results.json")
    with open(out, "w") as f:
        json.dump(results, f, indent=1)
    print(f"\n{len(results) - len(bad)}/{len(results)} keys matched the keymap; mismatches: {bad or 'none'}\nsaved {out}")
    return 1 if bad else 0
