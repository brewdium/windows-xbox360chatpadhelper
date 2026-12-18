"""Control channel (control.py): the tray and CLI talk to the background worker over localhost."""
import socket

from chatpad360 import control
from chatpad360.driver import State


def test_handle_command():
    st = State()
    assert control.handle_command(st, "") == st.snapshot()
    assert control.handle_command(st, "mode toggle")["mode"] == "mouse"
    assert control.handle_command(st, "mode")["mode"] == "gamepad"
    assert control.handle_command(st, "mode mouse")["mode"] == "mouse"
    assert control.handle_command(st, "pause")["paused"] is True
    assert control.handle_command(st, "resume")["paused"] is False
    control.handle_command(st, "reload")
    assert st.reload.is_set()


def test_unknown_commands_are_refused():
    """The worker runs as SYSTEM: it must only ever do the few harmless things it knows."""
    st = State()
    for bad in ("rm -rf /", "run notepad", "open C:\\", "exec calc"):
        assert "error" in control.handle_command(st, bad)
    assert st.snapshot() == State().snapshot()


def test_server_and_client_round_trip():
    st = State()
    srv = control.serve(st)
    try:
        assert control.request("status")["mode"] == "gamepad"
        assert control.request("mode toggle")["mode"] == "mouse" and st.mode == "mouse"
        assert "error" in control.request("mode banana")          # a bad value doesn't kill the server
        assert control.request("pause")["paused"] is True
        # Several commands on one connection
        with socket.create_connection((control.HOST, control.PORT), timeout=2) as s:
            s.sendall(b"resume\nstatus\n")
            data = b""
            while data.count(b"\n") < 2:
                data += s.recv(4096)
        assert data.count(b'"paused": false') == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_on_a_busy_port_returns_none(capsys):
    with socket.socket() as s:
        s.bind((control.HOST, control.PORT))
        s.listen()
        assert control.serve(State()) is None
    assert "not started" in capsys.readouterr().out


def test_request_without_a_server_returns_none():
    assert control.request("status", timeout=0.2) is None


def test_request_handles_garbage_and_early_close():
    with socket.socket() as srv:
        srv.bind((control.HOST, control.PORT))
        srv.listen()
        import threading

        def serve_once(reply):
            conn, _ = srv.accept()
            with conn:
                conn.recv(100)
                conn.sendall(reply)

        t = threading.Thread(target=serve_once, args=(b"not json\n",))
        t.start()
        assert control.request("status") is None
        t.join()
        t = threading.Thread(target=serve_once, args=(b'{"a": 1}',))   # closes without a newline
        t.start()
        assert control.request("status") == {"a": 1}
        t.join()
