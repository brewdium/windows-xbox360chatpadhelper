"""Command line. Run `chatpad360 help` for the list of commands."""
import argparse
import os
import sys
import types

from . import __version__

HELP = f"""Xbox 360 Chatpad helper {__version__}

Everyday:
  chatpad360 install          install the background service (asks for admin) - recommended
  chatpad360 uninstall        remove everything and give the controller back to Windows
  chatpad360 status           what's installed / running / connected

While installed:
  chatpad360 mouse            toggle mouse mode (same as holding Green + Orange)
  chatpad360 pause | resume   pause / resume chatpad typing
  chatpad360 reload           re-read the keymap after editing it
  chatpad360 stop | start     stop / start the background service (asks for admin)

Without installing (portable):
  chatpad360 run              run the driver in this window (Ctrl+C to stop)
  chatpad360 tray             run the driver with a tray icon

Troubleshooting:
  chatpad360 learn            show what each chatpad key sends, without typing
  chatpad360 run --raw        also print every USB packet
  chatpad360 confirm-keys     guided check of every key against the keymap
  chatpad360 driver status    which driver the controller uses
  chatpad360 driver winusb    switch the controller to WinUSB (asks for admin)
  chatpad360 driver revert    give the controller back to Microsoft's driver (asks for admin)
"""

ADMIN_COMMANDS = {"install", "uninstall", "stop", "start"}


def _windowed():
    return sys.stdout is None


def _pause_if(args):
    if getattr(args, "pause", False):
        try:
            input("\nPress Enter to close this window...")
        except EOFError:
            pass


def _need_admin(argv_tail, args):
    from .install import is_admin, relaunch_elevated
    if is_admin():
        return False
    print("Asking Windows for administrator rights...")
    try:
        code = relaunch_elevated(argv_tail)
    except Exception as e:
        print(f"Could not get administrator rights: {e}")
        code = 1
    sys.exit(code)


def cmd_status():
    from . import control, winusb
    from .install import is_installed, vigem_installed
    print(f"Xbox 360 Chatpad helper {__version__}\n")
    print("Background service :", "installed" if is_installed() else "not installed")
    reply = control.request("status")
    if reply:
        print("Driver             :", reply["status"], "| mode:", reply["mode"], "| typing paused" if reply["paused"] else "")
    else:
        print("Driver             : not running")
    print("ViGEm Bus driver   :", "installed" if vigem_installed() else "MISSING (no virtual gamepad)")
    ids = winusb.find_controllers()
    if not ids:
        print("Controllers        : none connected")
    for iid in ids:
        drv = winusb.driver_of(iid)
        note = "ready" if drv.lower() == "winusb" else "needs WinUSB (chatpad360 driver winusb)" if drv.lower() == "xusb22" else ""
        print(f"Controller         : {iid} on {drv or '?'} {note}")


def _control(cmd):
    from . import control
    reply = control.request(cmd)
    if reply is None:
        print("The background service isn't running (chatpad360 status).")
        return 1
    if "error" in reply:
        print(reply["error"])
        return 1
    print(f"mode: {reply['mode']}, typing {'paused' if reply['paused'] else 'on'}")
    return 0


def cmd_run(args):
    from . import control
    from .driver import State, run
    if control.request("status"):
        print("The background service is already driving the controller.\n"
              "Use it, or stop it first with: chatpad360 stop")
        return 1
    print("Running. Hold Green + Orange on the chatpad to toggle mouse mode. Ctrl+C to stop.\n")
    state = State()
    try:
        run(args, state)
    except KeyboardInterrupt:
        state.stop.set()
        print("stopped")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if _windowed():
        from .log import to_file
        from .paths import USER_LOG_DIR
        if not argv or argv[0] not in ("service", "worker"):
            to_file(os.path.join(USER_LOG_DIR, "chatpad360.log"))

    p = argparse.ArgumentParser(prog="chatpad360", add_help=False)
    p.add_argument("command", nargs="?", default=None)
    p.add_argument("rest", nargs="*")
    p.add_argument("--raw", action="store_true")
    p.add_argument("--no-gamepad", action="store_true")
    p.add_argument("--keymap", default=None)
    p.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-h", "--help", action="store_true")
    args = p.parse_args(argv)
    cmd = args.command

    if args.help or cmd in ("help", "-?", "/?"):
        print(HELP)
        return 0
    if cmd is None:
        # Double-clicked: windowed build -> tray; console build -> status + offer to install.
        if _windowed():
            cmd = "tray"
        else:
            from .install import is_installed
            cmd_status()
            if not is_installed():
                ans = input("\nInstall the chatpad helper now? [Y/n] ").strip().lower()
                if ans in ("", "y", "yes"):
                    argv, cmd = ["install"], "install"
                else:
                    print("\n" + HELP)
                    return 0
            else:
                print("\n" + HELP)
                ans = input("Type 'uninstall' to remove the chatpad helper, or press Enter to close: ").strip().lower()
                if ans != "uninstall":
                    return 0
                argv, cmd = ["uninstall"], "uninstall"

    if cmd in ADMIN_COMMANDS or (cmd == "driver" and args.rest[:1] in (["winusb"], ["revert"])):
        _need_admin([cmd, *args.rest], args)

    try:
        if cmd == "install":
            from .install import install
            install()
        elif cmd == "uninstall":
            from .install import uninstall
            uninstall()
        elif cmd == "status":
            cmd_status()
        elif cmd in ("mouse", "mode"):
            return _control("mode " + (args.rest[0] if args.rest else "toggle"))
        elif cmd in ("pause", "resume", "reload"):
            return _control(cmd)
        elif cmd in ("stop", "start"):
            from .install import is_installed, start_service, stop_service
            if not is_installed():
                print("The background service isn't installed (chatpad360 install).")
                return 1
            if cmd == "stop":
                stop_service()
                print("Background service stopped (it starts again at the next boot, or: chatpad360 start).")
            else:
                stop_service()   # make sure no half-stopped copy is left
                r = start_service()
                print("Background service started." if r.returncode == 0 else (r.stderr or r.stdout).strip())
        elif cmd in ("run", "learn"):
            ns = types.SimpleNamespace(keymap=args.keymap, learn=cmd == "learn", raw=args.raw, no_gamepad=args.no_gamepad)
            return cmd_run(ns)
        elif cmd == "tray":
            from .tray import main as tray_main
            tray_main()
        elif cmd == "confirm-keys":
            from .confirm_keys import main as ck
            return ck(args.rest or None)
        elif cmd == "driver":
            from . import winusb
            sub = args.rest[0] if args.rest else "status"
            ids = winusb.find_controllers()
            if not ids:
                print("No wired Xbox 360 controller connected.")
                return 1
            for iid in ids:
                if sub == "winusb":
                    print(iid, "->", winusb.install_winusb(iid))
                elif sub == "revert":
                    print(iid, "->", winusb.revert(iid))
                else:
                    print(iid, "driver:", winusb.driver_of(iid) or "?")
        elif cmd == "service":
            from .service import supervisor
            supervisor()
        elif cmd == "worker":
            from .service import worker
            worker()
        else:
            print(f"Unknown command {cmd!r}\n\n{HELP}")
            return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print(f"\nError: {e}")
        _pause_if(args)
        return 1
    _pause_if(args)
    return 0
