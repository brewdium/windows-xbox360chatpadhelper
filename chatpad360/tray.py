"""System-tray icon.

- Installed mode: the driver runs in the background service; the tray just shows its status and
  sends it commands (pause typing, mouse mode, reload keymap) through control.py.
- Portable mode (nothing installed): the tray runs the driver itself, as the signed-in user.
"""
import os
import subprocess
import threading
import types

import pystray
from PIL import Image, ImageDraw

from . import control
from .driver import State, run
from .log import log, to_file
from .paths import LOG_DIR, USER_LOG_DIR, keymap_path

COLORS = {"ok": "#3fb950", "mouse": "#58a6ff", "waiting": "#d29922", "paused": "#8b949e"}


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


class LocalBackend:
    """Runs the driver inside the tray process (portable mode)."""

    def __init__(self):
        self.state = State()
        args = types.SimpleNamespace(keymap=None, learn=False, raw=False, no_gamepad=False)
        threading.Thread(target=self._run, args=(args,), daemon=True).start()

    def _run(self, args):
        try:
            run(args, self.state)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.state.set_status(f"error: {e}")

    def snapshot(self):
        return self.state.snapshot()

    def command(self, cmd):
        return control.handle_command(self.state, cmd)

    def stop(self):
        self.state.stop.set()


class RemoteBackend:
    """Talks to the background service's worker."""

    def snapshot(self):
        return control.request("status") or {"status": "service not responding", "paused": False, "mode": "gamepad"}

    def command(self, cmd):
        return control.request(cmd)

    def stop(self):
        pass


def main():
    from .install import is_installed
    installed = is_installed()
    to_file(os.path.join(USER_LOG_DIR, "tray.log"))
    backend = RemoteBackend() if installed or control.request("status") else LocalBackend()
    log("tray started,", "service mode" if isinstance(backend, RemoteBackend) else "portable mode")
    snap = {"status": "starting", "paused": False, "mode": "gamepad"}
    icon = pystray.Icon("chatpad360", make_icon(COLORS["waiting"]), "Xbox 360 Chatpad: starting")
    stop = threading.Event()

    def refresh():
        s = snap["status"]
        if snap["paused"]:
            color = COLORS["paused"]
        elif not s.startswith("connected"):
            color = COLORS["waiting"]
        else:
            color = COLORS["mouse"] if snap["mode"] == "mouse" else COLORS["ok"]
        icon.icon = make_icon(color)
        extra = (" - mouse mode" if snap["mode"] == "mouse" else "") + (" - typing paused" if snap["paused"] else "")
        icon.title = f"Xbox 360 Chatpad: {s}{extra}"
        icon.update_menu()

    def poll():
        while not stop.is_set():
            new = backend.snapshot()
            if new != snap:
                snap.update(new)
                refresh()
            stop.wait(1.0)

    def do(cmd):
        def handler(_icon=None, _item=None):
            reply = backend.command(cmd)
            if reply and "error" not in reply:
                snap.update(reply)
                refresh()
        return handler

    def quit_(_icon, _item):
        stop.set()
        backend.stop()
        icon.stop()

    def open_logs(_icon, _item):
        folder = LOG_DIR if isinstance(backend, RemoteBackend) else USER_LOG_DIR
        os.startfile(folder if os.path.isdir(folder) else USER_LOG_DIR)

    icon.menu = pystray.Menu(
        pystray.MenuItem(lambda _: f"Status: {snap['status']}", None, enabled=False),
        pystray.MenuItem("Mouse mode (Green + Orange)", lambda i, it: do("mode toggle")(),
                         checked=lambda _: snap["mode"] == "mouse"),
        pystray.MenuItem("Pause chatpad typing", lambda i, it: do("resume" if snap["paused"] else "pause")(),
                         checked=lambda _: snap["paused"]),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Edit keymap", lambda i, it: subprocess.Popen(["notepad.exe", keymap_path()])),
        pystray.MenuItem("Reload keymap", lambda i, it: do("reload")()),
        pystray.MenuItem("Open log folder", open_logs),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Hide tray icon" if isinstance(backend, RemoteBackend) else "Exit", quit_),
    )
    threading.Thread(target=poll, daemon=True).start()
    icon.run()
    log("tray exited")
