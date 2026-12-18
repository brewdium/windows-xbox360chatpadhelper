# AGENTS.md: context for coding agents

This file has everything needed to work on this repo: what it is, how it's put together, the
hardware facts the code relies on, and how to test, build and release. Read it before changing anything.

## What this is

A **user-mode Windows driver** for the **Xbox 360 Chatpad** attached to a **wired** Xbox 360
controller (USB `045E:028E`). It is written in Python and shipped as two PyInstaller exes.

- Chatpad keys become keystrokes (`SendInput`).
- The gamepad is re-exposed as a virtual Xbox 360 controller through ViGEmBus (`vgamepad`), with rumble passed back.
- **Mouse mode** (hold Green + Orange): left stick moves the pointer, right stick scrolls, RB = left click, LB = right click.
  Other buttons send keys (keymap `mouse.buttons`): A = Enter, X = Ctrl, Y = Alt, B = Esc, Back = Tab,
  D-pad = arrows (single non-modifier keys repeat), Start = Ctrl+Alt+Del, right stick click = middle click,
  left stick click = Win+Tab, LT = Win+D. Values can be combos (`win+tab`, pressed in order, released in reverse)
  or `left_click` / `right_click` / `middle_click`. `left_trigger` / `right_trigger` count as pressed past 128 and
  released below 64 (hysteresis). In gamepad mode games get every button as normal.
- **Installed mode:** a SYSTEM background service, so typing works on the sign-in screen, lock screen, UAC prompts and admin windows.

Wireless controllers and receivers are **not** supported. They use a different protocol.

## Why it's built this way (the non-obvious bits)

1. **Microsoft's `xusb22` driver owns the whole USB device** but only exposes interface 0 (the gamepad).
   The chatpad is on **interface 2, endpoint 0x84**. So the device must be switched to **WinUSB**, and we
   then re-create the gamepad ourselves via ViGEmBus.
2. **The WinUSB switch uses Windows' own signed `C:\Windows\INF\winusb.inf`**, not Zadig or self-signed certs
   (`chatpad360/winusb.py`):
   - Build a class-driver list from that single INF with `DI_FLAGSEX_ALLOWEXCLUDEDDRVS`.
   - If empty, first set the device's class GUID to `USBDevice`.
   - Select the "WinUsb Device" node, then `DiInstallDevice`.
3. **Windows then says "reboot required".** Instead we send `IOCTL_USB_HUB_CYCLE_PORT` to the parent hub,
   which is a software unplug/replug. Don't `Disable-PnpDevice` while a reboot is pending: the disable
   sticks but the enable fails, leaving the device disabled (problem code 22).
4. **Revert** = `pnputil /remove-device <id>` + `pnputil /scan-devices`. Windows re-picks `xusb22` immediately.
5. **Session 0 can't inject input.** The scheduled task runs `chatpad360w.exe service` (the supervisor) as SYSTEM in
   session 0. The supervisor spawns `chatpad360w.exe worker` as SYSTEM **inside the active console session**:
   - `DuplicateTokenEx` + `SetTokenInformation(TokenSessionId)` + `CreateProcessAsUser`, desktop `winsta0\default`.
   - The worker attaches each sending thread to the current **input desktop** (`OpenInputDesktop` + `SetThreadDesktop`),
     which is how keys reach the secure Winlogon desktop (`inject.py`).
   - The worker is in a kill-on-close **job object** owned by the supervisor.
6. **PyInstaller one-file = launcher process + child.** `schtasks /End` only kills the launcher, so the supervisor
   watches its parent PID and exits with it; that closes the job, which kills the worker. Keep this. Without it,
   stopping the task leaves orphans.
7. **The tray runs as the user (not elevated)** and talks to the worker over **127.0.0.1:47360**,
   using line-delimited JSON (`control.py`). Commands are intentionally harmless: status / pause / resume / mode / reload.
   Never add commands that run programs or open files: the worker is SYSTEM.
8. **Ctrl+Alt+Del can't be faked with `SendInput`.** `inject.send_sas()` calls `SendSAS(FALSE)` from `sas.dll`, which works from
   the SYSTEM worker only when the `SoftwareSASGeneration` policy (`HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System`)
   allows services (1 or 3). The installer sets it only if needed, saves the old value in `HKLM\SOFTWARE\Chatpad360`,
   and uninstall restores it. In portable mode (not SYSTEM) the Start button does nothing.
9. **Keymaps are merged with the bundled default** (`driver.load_keymap`): an upgrade keeps the user's
   `C:\ProgramData\Chatpad360\keymap.json` but still gets new entries. Exception: `mouse.buttons` is taken whole
   if the user has it, so removing a binding sticks.
10. The tray never launches anything from the SYSTEM process. "Edit keymap" opens Notepad from the user's tray process.
   The installed keymap (`C:\ProgramData\Chatpad360\keymap.json`) is made user-writable with `icacls`.
   It is plain JSON data and is never executed.

## Repo map

| Path | What |
|---|---|
| `chatpad360/cli.py` | All commands (`install`, `status`, `run`, `learn`, `tray`, `service`, `worker`, …). Elevates via UAC for admin commands. |
| `chatpad360/driver.py` | USB device (`Controller`), `VirtualPad`, `State`, the main `run()` loop with reconnects, mode switching |
| `chatpad360/chatpad.py` | Chatpad key state machine: modifiers (hold / tap one-shot / double-tap caps), layers, repeat, LEDs, Green+Orange combo |
| `chatpad360/mouse.py` | Mouse mode: stick → pointer / scroll with deadzone and curve, RB/LB clicks, other buttons → keys (with repeat), Start → Ctrl+Alt+Del |
| `chatpad360/inject.py` | `SendInput` keyboard and mouse, VK table, input-desktop following |
| `chatpad360/winusb.py` | Driver switch (SetupAPI / newdev), port cycle, revert, controller enumeration |
| `chatpad360/service.py` | Supervisor (SYSTEM, session 0) and worker (SYSTEM, active session) |
| `chatpad360/install.py` | install / uninstall: copy files, keymap, ViGEm, WinUSB, scheduled task XML, HKLM Run tray |
| `chatpad360/control.py` | Localhost control server and client |
| `chatpad360/tray.py` | pystray icon. RemoteBackend (service) or LocalBackend (portable, runs the driver in-process) |
| `chatpad360/confirm_keys.py` | Guided per-key hardware check |
| `chatpad360/keymap.json` | Default keymap and options (bundled into the exe) |
| `chatpad360/paths.py` | Frozen vs source paths, install/data dirs, `self_command()` |
| `tests/` | pytest suite, hardware-free, one file per module (`test_<module>.py`). `conftest.py` has the shared fakes and the safety fixture |
| `pyproject.toml` | pytest and coverage settings, including the **80% minimum** (`fail_under`) |
| `docs/chatpad-cheat-sheet.jpg` | Shortcut cheat sheet shown at the top of the README (an image, made with an AI image tool) |
| `chatpad360.spec`, `build.py`, `run_chatpad360.py` | PyInstaller build (two exes from one Analysis) and zip |
| `.github/workflows/build.yml` | CI: tests + build on every push. Tag `v*` → GitHub Release |

## Hardware / protocol facts (verified on a real controller, bcdDevice 0x0114)

- Interfaces: 0 = gamepad (EP 0x81 in, 0x01 out), 1 = headset, **2 = chatpad (EP 0x84 in)**, 3 = security.
- **Chatpad init** (from xboxdrv `chatpad.cpp`):
  - `40 A9 A30C 4423`, `40 A9 2344 7F03`, `40 A9 5839 6832`. These three return a pipe error on 0x0114; that's fine.
  - `C0 A1 0000 E416` (read 2), then `40 A1 0000 E416` with data `09 00` (bcdDevice 0x0114) or `01 02` (0x0110), then `C0 A1 0000 E416` (read 2).
  - Wait 1 s, `41 00 001F 0002`; wait 1 s, `41 00 001E 0002`; then `41 00 001B 0002` (backlight on keypress).
- **Keep-alive:** alternate `41 00 001F 0002` / `41 00 001E 0002` every ~1 s, or the chatpad goes silent.
- **Key packet:** `00 MOD K1 K2 00`. MOD bits: 0x01 Shift, 0x02 Green, 0x04 Orange, 0x08 People.
  `F0 xx ...` packets are status/heartbeat and are ignored.
- **LEDs** (`41 00 <val> 0002`) as on/off: Shift 08/00, Green 09/01, Orange 0A/02, People 0B/03.
- **Gamepad endpoint messages:**
  - `08 03 xx`: chatpad attached when bit 0 is set.
  - `00 14 …`: input report. Buttons in bytes 2–3, same bit layout as XInput `wButtons`; triggers 4–5; sticks int16 LE at 6, 8, 10, 12.
- **Gamepad out:** rumble `00 08 00 LL SS 00 00 00`; ring LED `01 03 NN` (06–09 = player 1–4, 0A = rotating, used for mouse mode).
- All 47 scancodes in `keymap.json` were confirmed on hardware. The green/orange legends match a US chatpad.
- All four modifier LEDs and the backlight-on-keypress (`0x1B`) were confirmed on hardware.
- Confirmed on hardware with the installed service (v0.1.1): typing on the sign-in screen, mouse mode with the default speeds, and recovery after a real unplug/replug through a USB switcher.
- **ViGEm's virtual X360 pad has the same USB ID (`045E:028E`, instance `…\01`)** but its parent is `ROOT\SYSTEM\…`.
  `winusb.find_controllers()` only returns devices whose parent is a USB hub. Never relax this, or the
  service would switch the virtual pad to WinUSB.
- vgamepad only removes its target in `__del__`. `driver.VirtualPad.close()` removes it explicitly, otherwise a
  reconnect fails with `VIGEM_ERROR_TARGET_NOT_PLUGGED_IN`.
- Right after a pad is plugged in, ViGEm can briefly refuse the rumble callback (`register_notification`) with
  `VIGEM_ERROR_TARGET_NOT_PLUGGED_IN`. `VirtualPad` retries for ~5 s and **removes the pad on any failure**:
  a failed attempt that leaves its target plugged in becomes a ghost second controller.
- Reconnects are tested by software port cycles (`winusb.cycle_port`), which look like a real unplug/replug to Windows.
  Expect about 3 s from replug to typing.

## Testing

```powershell
pip install -r requirements-dev.txt  # pytest, pytest-cov
python -m pytest                     # the full suite with branch coverage; fails below 80% (CI enforces this)
python -m chatpad360 status          # what's installed / connected
python -m chatpad360 learn           # hardware: prints keys instead of typing (stop the service first)
python -m chatpad360 run --raw       # hardware: run in console with USB packet dump
python -m chatpad360 confirm-keys    # hardware: guided key check
```

- **The suite is hardware-free and safe to run on a PC with the service installed.** The autouse `safety` fixture in
  `tests/conftest.py` replaces `user32` (nothing is typed), `sas.dll`, every system command (`schtasks`, `msiexec`,
  `icacls`, `pnputil`, PowerShell), UAC elevation and the driver-changing SetupAPI/newdev/kernel32 calls, and moves the
  control port so tests never talk to the real service. Keep it that way: new code that touches the system needs a fake.
- **Every change needs tests.** Coverage is ~99% with branch coverage; CI fails under 80%. Don't lower `fail_under`,
  and don't use `# pragma: no cover` to get past it.
- Timing: Windows' `time.monotonic()` ticks every ~15 ms. Tests that wait should wait well past that, or use
  `conftest.wait_for()`. Loops with long sleeps get `conftest.fast_time()` patched in.
- Only **one** process can claim the controller. Stop the service (`chatpad360 stop`, admin) before using `run`, `learn` or `confirm-keys`.
- Logs:
  - Service and worker: `C:\ProgramData\Chatpad360\logs\` (`service.log`, `worker.log`).
  - Tray and portable mode: `%LOCALAPPDATA%\Chatpad360\`.
- You can't test sign-in-screen typing and mouse "feel" headlessly. Ask the user.
- Don't inject real keystrokes while the user is away: they land in whatever window has focus.

## Build & release

- `python build.py` runs the tests (pytest, 80% coverage minimum), writes `version_info.txt` from `chatpad360/__init__.py:__version__`,
  runs PyInstaller (`chatpad360.spec`), and zips `dist/Chatpad360-<version>.zip`.
- **Release checklist:**
  1. Bump `__version__` in `chatpad360/__init__.py`.
  2. Update the version in the README's install step (`Chatpad360-X.Y.Z.zip`). The tests fail if it doesn't match `__version__`.
     Run `python -m pytest` before tagging.
  3. If shortcuts changed, the cheat sheet image is out of date: tell the user (see Conventions).
  4. Commit, `git tag -a vX.Y.Z -m vX.Y.Z`, push the commit and the tag. CI builds and publishes the GitHub Release.
     The tag must match `__version__`; CI checks this.
  5. Add a short "What's new in X.Y.Z" section to the top of the release notes (`gh release edit`).
     The generic install text comes from `.github/release-notes.md`.
- Pinned dependencies are in `requirements.txt` / `requirements-build.txt`.
- **`pip install vgamepad` launches the ViGEmBus MSI interactively** from its setup.py, which hangs CI and
  surprises users. Set `VGAMEPAD_SKIP_VIGEMBUS_INSTALL=true` before installing. CI does this in the workflow `env`.
- The exes are unsigned, so SmartScreen warns. Documented in the README.

## Conventions

- Python 3.12, Windows-only APIs via `ctypes` and `pywin32`. Keep heavy imports (`vgamepad`, `win32*`) lazy, so the tests and CLI start fast and CI can import modules.
- Keep the README friendly and scannable (tables, short sections, `<details>` for the long bits). Put deep technical detail here instead.
- **Changing a shortcut?** Update the README tables **and** tell the user that `docs/chatpad-cheat-sheet.jpg` is now out of date.
  It's an image, so it can't be edited as text; the user regenerates it.
- When adding a dependency or learning from another project, credit it in the README "Credits" tables and in `THIRD_PARTY_NOTICES.md` (with its license if it is bundled).
- Never commit personal data (logs, `confirm_results.json`, machine-specific instance IDs).
- Commit messages: imperative summary line. Explain *why* in the body when it isn't obvious.
