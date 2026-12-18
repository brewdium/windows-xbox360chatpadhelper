"""Command line (cli.py)."""
import sys
import types

import pytest

from chatpad360 import cli, control, install, winusb


@pytest.fixture
def env(monkeypatch):
    """Everything cli touches, faked. Tweak the attributes per test."""
    e = types.SimpleNamespace(installed=True, admin=True, reply=None, controllers=[], drivers={}, calls=[],
                              inputs=[], vigem=True)
    monkeypatch.setattr(install, "is_installed", lambda: e.installed)
    monkeypatch.setattr(install, "is_admin", lambda: e.admin)
    monkeypatch.setattr(install, "vigem_installed", lambda: e.vigem)
    monkeypatch.setattr(control, "request", lambda cmd, timeout=1.0: (e.calls.append(("request", cmd)), e.reply)[1])
    monkeypatch.setattr(winusb, "find_controllers", lambda: e.controllers)
    monkeypatch.setattr(winusb, "driver_of", lambda iid: e.drivers.get(iid, ""))
    monkeypatch.setattr("builtins.input", lambda prompt="": e.inputs.pop(0) if e.inputs else "")
    for name in ("install", "uninstall", "stop_service"):
        monkeypatch.setattr(install, name, lambda n=name: e.calls.append(n))
    monkeypatch.setattr(install, "start_service",
                        lambda: e.calls.append("start_service") or types.SimpleNamespace(returncode=0, stdout="", stderr=""))
    return e


def test_help(env, capsys):
    for argv in (["help"], ["--help"], ["/?"]):
        assert cli.main(argv) == 0
    assert "chatpad360 install" in capsys.readouterr().out


def test_unknown_command(env, capsys):
    assert cli.main(["frobnicate"]) == 2
    assert "Unknown command" in capsys.readouterr().out


def test_status(env, capsys):
    env.reply = {"status": "connected", "mode": "mouse", "paused": True}
    env.controllers = ["USB\\A", "USB\\B", "USB\\C"]
    env.drivers = {"USB\\A": "WINUSB", "USB\\B": "xusb22"}
    env.vigem = False
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "installed" in out and "connected | mode: mouse | typing paused" in out and "MISSING" in out
    assert "USB\\A on WINUSB ready" in out and "needs WinUSB" in out and "USB\\C on ?" in out
    env.reply, env.controllers, env.installed = None, [], False
    cli.cmd_status()
    out = capsys.readouterr().out
    assert "not running" in out and "none connected" in out and "not installed" in out


@pytest.mark.parametrize("argv, sent", [(["mouse"], "mode toggle"), (["mode", "gamepad"], "mode gamepad"),
                                         (["pause"], "pause"), (["resume"], "resume"), (["reload"], "reload")])
def test_control_commands(env, capsys, argv, sent):
    env.reply = {"status": "connected", "mode": "gamepad", "paused": False}
    assert cli.main(argv) == 0
    assert ("request", sent) in env.calls and "typing on" in capsys.readouterr().out


def test_control_errors(env, capsys):
    assert cli.main(["pause"]) == 1
    assert "isn't running" in capsys.readouterr().out
    env.reply = {"error": "unknown command"}
    assert cli.main(["mode", "x"]) == 1


def test_admin_commands_elevate_when_needed(env, monkeypatch):
    env.admin = False
    relaunched = []
    monkeypatch.setattr(install, "relaunch_elevated", lambda argv: relaunched.append(argv) or 0)
    with pytest.raises(SystemExit) as e:
        cli.main(["install"])
    assert e.value.code == 0 and relaunched == [["install"]]

    def fail(argv):
        raise OSError("user said no")
    monkeypatch.setattr(install, "relaunch_elevated", fail)
    with pytest.raises(SystemExit) as e:
        cli.main(["driver", "winusb"])
    assert e.value.code == 1


def test_install_uninstall_stop_start(env, capsys):
    assert cli.main(["install"]) == 0 and cli.main(["uninstall"]) == 0
    assert cli.main(["stop"]) == 0 and cli.main(["start"]) == 0
    assert env.calls == ["install", "uninstall", "stop_service", "stop_service", "start_service"]
    env.installed = False
    assert cli.main(["stop"]) == 1
    assert "isn't installed" in capsys.readouterr().out


def test_start_reports_failure(env, monkeypatch, capsys):
    monkeypatch.setattr(install, "start_service", lambda: types.SimpleNamespace(returncode=1, stdout="", stderr="Access denied"))
    cli.main(["start"])
    assert "Access denied" in capsys.readouterr().out


def test_errors_are_reported_and_window_can_pause(env, monkeypatch, capsys):
    def boom():
        raise RuntimeError("schtasks failed")
    monkeypatch.setattr(install, "install", boom)
    env.inputs = [""]
    assert cli.main(["install", "--pause"]) == 1
    assert "Error: schtasks failed" in capsys.readouterr().out and env.inputs == []

    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    assert cli.main(["status", "--pause"]) == 0


def test_ctrl_c(env, monkeypatch):
    def interrupted():
        raise KeyboardInterrupt
    monkeypatch.setattr(install, "install", interrupted)
    assert cli.main(["install"]) == 130


def test_run_and_learn(env, monkeypatch, capsys):
    got = []

    def fake_run(args, state):
        got.append(args)
        raise KeyboardInterrupt
    monkeypatch.setattr("chatpad360.driver.run", fake_run)
    assert cli.main(["learn", "--raw", "--keymap", "k.json"]) == 0
    assert got[0].learn and got[0].raw and got[0].keymap == "k.json" and "stopped" in capsys.readouterr().out
    assert cli.main(["run", "--no-gamepad"]) == 0 and got[1].no_gamepad and not got[1].learn
    env.reply = {"status": "connected"}
    assert cli.main(["run"]) == 1                      # the service already has the controller
    assert "already driving" in capsys.readouterr().out


def test_driver_subcommands(env, monkeypatch, capsys):
    assert cli.main(["driver"]) == 1
    env.controllers, env.drivers = ["USB\\A"], {"USB\\A": "xusb22"}
    monkeypatch.setattr(winusb, "install_winusb", lambda iid: "switched to WinUSB")
    monkeypatch.setattr(winusb, "revert", lambda iid: "back on xusb22")
    for sub in ("status", "winusb", "revert"):
        assert cli.main(["driver", sub]) == 0
    out = capsys.readouterr().out
    assert "driver: xusb22" in out and "switched to WinUSB" in out and "back on xusb22" in out


def test_tray_confirm_service_worker(env, monkeypatch):
    called = []
    monkeypatch.setattr("chatpad360.tray.main", lambda: called.append("tray"))
    monkeypatch.setattr("chatpad360.confirm_keys.main", lambda keys: called.append(("confirm", keys)) or 0)
    monkeypatch.setattr("chatpad360.service.supervisor", lambda: called.append("service"))
    monkeypatch.setattr("chatpad360.service.worker", lambda: called.append("worker"))
    assert cli.main(["tray"]) == 0
    assert cli.main(["confirm-keys", "q", "w"]) == 0
    cli.main(["service"])
    cli.main(["worker"])
    assert called == ["tray", ("confirm", ["q", "w"]), "service", "worker"]


def test_double_click_console_offers_install(env, capsys):
    env.installed, env.inputs = False, ["y"]
    assert cli.main([]) == 0 and "install" in env.calls
    env.inputs = ["n"]
    assert cli.main([]) == 0
    assert "chatpad360 install" in capsys.readouterr().out


def test_double_click_console_when_installed_offers_uninstall(env):
    env.inputs = [""]
    assert cli.main([]) == 0 and "uninstall" not in env.calls
    env.inputs = ["uninstall"]
    cli.main([])
    assert "uninstall" in env.calls


def test_windowed_build_logs_to_file_and_opens_tray(env, monkeypatch, tmp_path):
    logged = []
    monkeypatch.setattr(cli, "_windowed", lambda: True)
    monkeypatch.setattr("chatpad360.log.to_file", lambda p: logged.append(p))
    monkeypatch.setattr("chatpad360.tray.main", lambda: logged.append("tray"))
    assert cli.main([]) == 0
    assert logged[0].endswith("chatpad360.log") and logged[1] == "tray"
    monkeypatch.setattr("chatpad360.service.worker", lambda: None)
    logged.clear()
    cli.main(["worker"])                               # the service writes its own log
    assert logged == []


def test_windowed_detection():
    assert cli._windowed() is (sys.stdout is None)


def test_module_entry_point(monkeypatch):
    import runpy
    monkeypatch.setattr(sys, "argv", ["chatpad360", "help"])
    with pytest.raises(SystemExit) as e:
        runpy.run_module("chatpad360", run_name="__main__")
    assert e.value.code == 0

