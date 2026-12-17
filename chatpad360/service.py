"""Background service (installed mode).

  supervisor  - started at boot by the "Chatpad360" scheduled task, runs as SYSTEM in session 0.
                Keeps exactly one worker running in the session that owns the screen
                (the sign-in screen at boot, then your desktop), restarting it if it exits or
                the active session changes. Also puts newly plugged-in controllers on WinUSB.
  worker      - the actual driver. Runs as SYSTEM inside the active session, so its keystrokes
                reach the sign-in screen, the lock screen, UAC prompts and admin windows.
                The tray talks to it through control.py.

Session 0 (where services live) cannot send input to anyone's screen; that is why the work
happens in a separate worker process placed into the active session.
"""
import os
import time
import types

from . import control, inject
from .driver import State, run
from .log import log, to_file
from .paths import LOG_DIR, self_command, source_root

NO_SESSION = 0xFFFFFFFF


def _enable_privileges(*names):
    import win32api
    import win32security
    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(),
                                         win32security.TOKEN_ADJUST_PRIVILEGES | win32security.TOKEN_QUERY)
    privs = []
    for n in names:
        try:
            privs.append((win32security.LookupPrivilegeValue(None, n), win32security.SE_PRIVILEGE_ENABLED))
        except Exception:
            pass
    win32security.AdjustTokenPrivileges(tok, False, privs)


def _make_kill_on_close_job():
    import win32job
    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    return job


def _spawn_worker(session_id, job):
    """Start `worker` as SYSTEM inside the given session, on its interactive window station."""
    import subprocess
    import win32api
    import win32con
    import win32job
    import win32process
    import win32profile
    import win32security

    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_ALL_ACCESS)
    dup = win32security.DuplicateTokenEx(tok, win32security.SecurityImpersonation,
                                         win32security.TOKEN_ALL_ACCESS, win32security.TokenPrimary)
    win32security.SetTokenInformation(dup, win32security.TokenSessionId, session_id)
    si = win32process.STARTUPINFO()
    si.lpDesktop = "winsta0\\default"
    env = win32profile.CreateEnvironmentBlock(dup, False)
    cmd = subprocess.list2cmdline(self_command(True, "worker"))
    cwd = os.path.dirname(self_command(True)[0]) if getattr(__import__("sys"), "frozen", False) else source_root()
    flags = win32con.CREATE_NO_WINDOW | win32con.CREATE_UNICODE_ENVIRONMENT | win32process.CREATE_BREAKAWAY_FROM_JOB
    try:
        hp, ht, pid, _ = win32process.CreateProcessAsUser(dup, None, cmd, None, None, False, flags, env, cwd, si)
    except Exception:
        # Not allowed to break away from the task scheduler's job: start inside it instead.
        flags &= ~win32process.CREATE_BREAKAWAY_FROM_JOB
        hp, ht, pid, _ = win32process.CreateProcessAsUser(dup, None, cmd, None, None, False, flags, env, cwd, si)
    try:
        win32job.AssignProcessToJobObject(job, hp)
    except Exception as e:
        log("could not add worker to job (it may outlive the supervisor):", e)
    ht.Close()
    return hp, pid


def supervisor():
    to_file(os.path.join(LOG_DIR, "service.log"))
    import win32con
    import win32event
    import win32process
    import win32ts

    from . import winusb

    log("supervisor started, pid", os.getpid())
    _enable_privileges("SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege")
    job = _make_kill_on_close_job()
    # A PyInstaller one-file exe runs as launcher + child. When Task Scheduler stops the task it only
    # kills the launcher (our parent), so watch it and stop with it. Exiting closes the job, which
    # kills the worker too.
    parent = None
    if getattr(__import__("sys"), "frozen", False):
        import win32api
        try:
            parent = win32api.OpenProcess(win32con.SYNCHRONIZE, False, os.getppid())
        except Exception as e:
            log("cannot watch parent process:", e)
    proc = pid = session = None
    started = 0.0
    next_driver_check = 0.0
    while True:
        if parent is not None and win32event.WaitForSingleObject(parent, 0) == win32con.WAIT_OBJECT_0:
            log("task stopped; supervisor exiting")
            if proc is not None:
                win32process.TerminateProcess(proc, 0)
            return
        # Put any controller still on Microsoft's driver onto WinUSB (e.g. a second controller).
        if time.monotonic() >= next_driver_check:
            next_driver_check = time.monotonic() + 10
            try:
                for iid in winusb.find_controllers():
                    if winusb.driver_of(iid).lower() == "xusb22":
                        log(f"{iid} is on xusb22:", winusb.install_winusb(iid))
            except Exception as e:
                log("driver check failed:", e)

        active = win32ts.WTSGetActiveConsoleSessionId()
        if proc is not None and win32event.WaitForSingleObject(proc, 0) == win32con.WAIT_OBJECT_0:
            code = win32process.GetExitCodeProcess(proc)
            log(f"worker {pid} exited with code {code}")
            proc.Close()
            proc = None
            if time.monotonic() - started < 10:
                time.sleep(5)   # crashing straight away: don't spin
        if proc is not None and active != session:
            log(f"active session changed {session} -> {active}; moving worker")
            win32process.TerminateProcess(proc, 0)
            proc.Close()
            proc = None
            time.sleep(1)       # let it release the USB device
        if proc is None and active != NO_SESSION:
            try:
                proc, pid = _spawn_worker(active, job)
                session, started = active, time.monotonic()
                log(f"worker {pid} started in session {active}")
            except Exception as e:
                log("could not start worker:", repr(e))
                time.sleep(5)
        time.sleep(1)


def worker():
    to_file(os.path.join(LOG_DIR, "worker.log"))
    log("worker started, pid", os.getpid())
    inject.follow_input_desktop = True
    state = State()
    srv = control.serve(state)
    if srv is None:
        log("another worker already owns the control port; exiting")
        return
    args = types.SimpleNamespace(keymap=None, learn=False, raw=False, no_gamepad=False)
    run(args, state)
