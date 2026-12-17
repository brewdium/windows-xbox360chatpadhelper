"""Control channel between the background worker (runs as SYSTEM) and the tray (runs as the user).

Line-based JSON over TCP on 127.0.0.1 only. Commands are deliberately harmless:
  status | pause | resume | mode <gamepad|mouse|toggle> | reload
"""
import json
import socket
import socketserver
import threading

from .log import log

HOST, PORT = "127.0.0.1", 47360


def serve(state):
    """Start the control server in a background thread. Returns the server (or None if the port is busy)."""

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            for raw in self.rfile:
                try:
                    reply = handle_command(state, raw.decode("utf-8", "replace").strip())
                except Exception as e:  # never let a bad request kill the worker
                    reply = {"error": str(e)}
                self.wfile.write((json.dumps(reply) + "\n").encode())

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = False

    try:
        srv = Server((HOST, PORT), Handler)
    except OSError as e:
        log(f"control server not started ({e})")
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"control server listening on {HOST}:{PORT}")
    return srv


def handle_command(state, line):
    parts = line.split()
    cmd = parts[0] if parts else "status"
    if cmd == "pause":
        state.paused = True
    elif cmd == "resume":
        state.paused = False
    elif cmd == "mode":
        arg = parts[1] if len(parts) > 1 else "toggle"
        state.toggle_mode() if arg == "toggle" else state.set_mode(arg)
    elif cmd == "reload":
        state.reload.set()
    elif cmd != "status":
        return {"error": f"unknown command {cmd!r}"}
    return state.snapshot()


def request(cmd="status", timeout=1.0):
    """Send one command to the worker. Returns its reply dict, or None if no worker is listening."""
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout) as s:
            s.sendall((cmd + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            return json.loads(data.decode())
    except (OSError, ValueError):
        return None
