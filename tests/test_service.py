"""Background service (service.py): supervisor and worker, with pywin32 replaced by scripted fakes."""
import sys
import types

import pytest

from chatpad360 import service

WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 258


class Handle:
    def __init__(self, name):
        self.name, self.closed, self.exited = name, False, False

    def Close(self):
        self.closed = True


class FakeWin:
    """One object playing all the pywin32 modules the service uses."""

    def __init__(self):
        self.log, self.sessions, self.spawn_errors = [], [], []
        self.parent_exit_after = None              # supervisor loop iterations before the task "stops"
        self.loops = 0
        self.breakaway_denied = False
        self.assign_fails = False
        self.procs = []

    def modules(self):
        w = self
        api = types.SimpleNamespace(GetCurrentProcess=lambda: "me", OpenProcess=lambda *a: Handle("parent"))
        sec = types.SimpleNamespace(
            TOKEN_ADJUST_PRIVILEGES=1, TOKEN_QUERY=2, TOKEN_ALL_ACCESS=3, SE_PRIVILEGE_ENABLED=4,
            SecurityImpersonation=5, TokenPrimary=6, TokenSessionId=7,
            OpenProcessToken=lambda p, a: "tok",
            LookupPrivilegeValue=lambda s, n: (_ for _ in ()).throw(KeyError(n)) if n == "SeMissing" else n,
            AdjustTokenPrivileges=lambda t, d, privs: w.log.append(("privs", [p for p, _ in privs])),
            DuplicateTokenEx=lambda *a: "dup",
            SetTokenInformation=lambda t, kind, sid: w.log.append(("session", sid)))
        job = types.SimpleNamespace(
            JobObjectExtendedLimitInformation=9, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE=0x2000,
            CreateJobObject=lambda *a: "job",
            QueryInformationJobObject=lambda j, k: {"BasicLimitInformation": {"LimitFlags": 0}},
            SetInformationJobObject=lambda j, k, info: w.log.append(("job", info["BasicLimitInformation"]["LimitFlags"])),
            AssignProcessToJobObject=w._assign)
        con = types.SimpleNamespace(SYNCHRONIZE=1, WAIT_OBJECT_0=WAIT_OBJECT_0, CREATE_NO_WINDOW=0x08000000,
                                    CREATE_UNICODE_ENVIRONMENT=0x400)
        ev = types.SimpleNamespace(WaitForSingleObject=w._wait)
        proc = types.SimpleNamespace(CREATE_BREAKAWAY_FROM_JOB=0x01000000, STARTUPINFO=types.SimpleNamespace,
                                     CreateProcessAsUser=w._create, GetExitCodeProcess=lambda h: 7,
                                     TerminateProcess=lambda h, c: w.log.append(("terminate", h.name)))
        prof = types.SimpleNamespace(CreateEnvironmentBlock=lambda t, i: {})
        ts = types.SimpleNamespace(WTSGetActiveConsoleSessionId=w._session)
        return {"win32api": api, "win32security": sec, "win32job": job, "win32con": con, "win32event": ev,
                "win32process": proc, "win32profile": prof, "win32ts": ts}

    def _assign(self, job, h):
        if self.assign_fails:
            raise OSError("access denied")
        self.log.append(("assign", h.name))

    def _create(self, tok, app, cmd, pa, ta, inherit, flags, env, cwd, si):
        if flags & 0x01000000 and self.breakaway_denied:
            raise OSError("breakaway not allowed")
        if self.spawn_errors and self.spawn_errors.pop(0):
            raise OSError("cannot create process")
        h = Handle(f"worker{len(self.procs) + 1}")
        self.procs.append(h)
        self.log.append(("spawn", h.name, si.lpDesktop, "worker" in cmd))
        return h, Handle("thread"), 1000 + len(self.procs), 0

    def _wait(self, h, timeout):
        if h.name == "parent":
            self.loops += 1
            return WAIT_OBJECT_0 if self.parent_exit_after is not None and self.loops > self.parent_exit_after else WAIT_TIMEOUT
        return WAIT_OBJECT_0 if h.exited else WAIT_TIMEOUT

    def _session(self):
        return self.sessions.pop(0) if len(self.sessions) > 1 else self.sessions[0]


@pytest.fixture
def win(monkeypatch):
    w = FakeWin()
    for name, mod in w.modules().items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(service, "to_file", lambda p: None)
    clock = {"t": 0.0}

    def monotonic():
        clock["t"] += 3.0                              # time moves on, so the 10 s driver check repeats
        return clock["t"]
    monkeypatch.setattr(service, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=monotonic))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    return w


def test_enable_privileges_skips_unknown(win):
    service._enable_privileges("SeTcbPrivilege", "SeMissing")
    assert win.log == [("privs", ["SeTcbPrivilege"])]


def test_kill_on_close_job(win):
    assert service._make_kill_on_close_job() == "job" and win.log == [("job", 0x2000)]


def test_spawn_worker_in_session(win):
    hp, pid = service._spawn_worker(3, "job")
    assert ("session", 3) in win.log and ("spawn", "worker1", "winsta0\\default", True) in win.log
    assert ("assign", "worker1") in win.log and pid == 1001


def test_spawn_worker_fallbacks(win, capsys, monkeypatch):
    monkeypatch.setattr(sys, "frozen", False)
    win.breakaway_denied, win.assign_fails = True, True
    hp, pid = service._spawn_worker(1, "job")
    assert hp.name == "worker1" and "may outlive the supervisor" in capsys.readouterr().out


def test_supervisor_keeps_one_worker_in_the_active_session(win, monkeypatch, capsys):
    spawned = []

    def spawn(sid, job):
        h = Handle(f"w{len(spawned) + 1}")
        spawned.append((h.name, sid))
        return h, 1000 + len(spawned)
    monkeypatch.setattr(service, "_spawn_worker", spawn)
    monkeypatch.setattr("chatpad360.winusb.find_controllers", lambda: ["USB\\A"])
    monkeypatch.setattr("chatpad360.winusb.driver_of", lambda iid: "xusb22")
    monkeypatch.setattr("chatpad360.winusb.install_winusb", lambda iid: "switched to WinUSB")
    # One active-session reading per loop: sign-in screen (1), a user session (2), nobody (-1), another user (3).
    win.sessions = [1, 1, 1, 2, 0xFFFFFFFF, 3, 3]
    win.parent_exit_after = 7
    checks = {"w1": 0}
    orig_wait = win._wait

    def wait(h, t):
        if h.name == "w1":                                           # the first worker crashes on loop 3
            checks["w1"] += 1
            return WAIT_OBJECT_0 if checks["w1"] > 1 else WAIT_TIMEOUT
        return orig_wait(h, t)
    sys.modules["win32event"].WaitForSingleObject = wait
    service.supervisor()
    out = capsys.readouterr().out
    assert "is on xusb22: switched to WinUSB" in out
    assert "exited with code 7" in out                               # crash noticed, restarted
    assert "active session changed 1 -> 2" in out                    # follows the screen to another session
    assert spawned == [("w1", 1), ("w2", 1), ("w3", 2), ("w4", 3)]   # never one while nobody is on screen
    assert "task stopped; supervisor exiting" in out
    assert ("terminate", "w4") in win.log                            # the last worker is stopped too


def test_supervisor_survives_errors(win, monkeypatch, capsys):
    def broken():
        raise RuntimeError("setupapi")
    monkeypatch.setattr("chatpad360.winusb.find_controllers", broken)
    win.sessions = [1]
    win.spawn_errors = [True, True]                                  # with and without breakaway
    win.parent_exit_after = 2
    service.supervisor()
    out = capsys.readouterr().out
    assert "driver check failed" in out and "could not start worker" in out and "started in session 1" in out


def test_supervisor_without_parent_handle(win, monkeypatch, capsys):
    def no_parent(*a):
        raise OSError("gone")
    sys.modules["win32api"].OpenProcess = no_parent
    monkeypatch.setattr("chatpad360.winusb.find_controllers", lambda: [])
    calls = {"n": 0}

    def session():
        calls["n"] += 1
        if calls["n"] > 3:
            raise SystemExit                                         # stop the endless loop
        return 1
    sys.modules["win32ts"].WTSGetActiveConsoleSessionId = session
    with pytest.raises(SystemExit):
        service.supervisor()
    assert "cannot watch parent process" in capsys.readouterr().out


def test_worker(monkeypatch, capsys):
    import chatpad360.inject as inject
    ran = []
    monkeypatch.setattr(service, "to_file", lambda p: None)
    monkeypatch.setattr(service.control, "serve", lambda st: "server")
    monkeypatch.setattr(service, "run", lambda args, st: ran.append((args, st)))
    service.worker()
    assert inject.follow_input_desktop is True and len(ran) == 1 and not ran[0][0].learn
    monkeypatch.setattr(service.control, "serve", lambda st: None)
    ran.clear()
    service.worker()
    assert ran == [] and "already owns the control port" in capsys.readouterr().out
