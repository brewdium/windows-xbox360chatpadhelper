"""System-tray front end for the chatpad driver (no console window when run with pythonw).

    pythonw -m chatpad360.tray
"""
import argparse
import os
import sys
import threading

LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "chatpad360")
LOG_FILE = os.path.join(LOG_DIR, "chatpad360.log")

# pythonw has no console: send output to a log file before anything prints.
if sys.stdout is None or not sys.stdout.isatty():
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
        os.replace(LOG_FILE, LOG_FILE + ".old")
    sys.stdout = sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)

import pystray
from PIL import Image, ImageDraw

from .driver import HERE, State, log, run

COLORS = {"connected": "#3fb950", "waiting": "#d29922", "paused": "#8b949e", "error": "#f85149"}


def make_icon(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 14, 60, 50), radius=10, fill="#20252b", outline=color, width=4)
    for row, y in enumerate((22, 31)):
        for i in range(6):
            x = 11 + i * 8 + (row * 3)
            d.rectangle((x, y, x + 5, y + 5), fill="#e6edf3")
    d.rectangle((20, 40, 44, 44), fill="#e6edf3")
    return img


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--keymap", default=os.path.join(HERE, "keymap.json"))
    args = p.parse_args()
    args.learn = args.raw = args.no_gamepad = False

    state = State()
    icon = pystray.Icon("chatpad360", make_icon(COLORS["waiting"]), "Xbox 360 Chatpad: starting")

    def refresh(_=None):
        s = state.status
        color = COLORS["paused"] if state.paused else COLORS["connected"] if s.startswith("connected") else COLORS["waiting"]
        icon.icon = make_icon(color)
        icon.title = f"Xbox 360 Chatpad: {s}" + (" (typing paused)" if state.paused else "")
        icon.update_menu()

    state.on_status = refresh

    def toggle_pause(_, __):
        state.paused = not state.paused
        log("typing", "paused" if state.paused else "resumed")
        refresh()

    def quit_(_, __):
        state.stop.set()
        icon.stop()

    icon.menu = pystray.Menu(
        pystray.MenuItem(lambda _: f"Status: {state.status}", None, enabled=False),
        pystray.MenuItem("Pause chatpad typing", toggle_pause, checked=lambda _: state.paused),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Edit keymap", lambda: os.startfile(args.keymap)),
        pystray.MenuItem("Reload keymap", lambda: state.reload.set()),
        pystray.MenuItem("Open log", lambda: os.startfile(LOG_FILE) if os.path.exists(LOG_FILE) else None),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit", quit_),
    )

    def worker():
        try:
            run(args, state)
        except Exception as e:
            log("driver crashed:", repr(e))
            import traceback
            traceback.print_exc()
            state.set_status(f"error: {e}")

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    log("tray started")
    icon.run()
    t.join(timeout=5)
    log("tray exited")


if __name__ == "__main__":
    main()
