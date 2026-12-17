# Xbox 360 Chatpad driver for Windows (wired controller)

A user-mode driver that makes the Xbox 360 Chatpad work as a keyboard on Windows, while the
controller keeps working as a normal Xbox 360 gamepad in games.

Windows' own Xbox 360 driver (`xusb22`) only exposes the gamepad; the chatpad talks on a separate
USB interface (interface 2, endpoint `0x84`) that `xusb22` never exposes. So:

1. The controller is switched to Microsoft's generic **WinUSB** driver (inbox, Microsoft-signed `winusb.inf`).
2. `chatpad360` reads the gamepad **and** chatpad directly over libusb:
   - chatpad keys -> Windows keystrokes (`SendInput`), with Shift / Green / Orange layers and LEDs
   - gamepad -> a virtual Xbox 360 controller through **ViGEmBus**, with rumble and player LED passed back

Nothing is written to the controller; it works as before on an Xbox or another PC.
The protocol (init sequence, keep-alive, key codes, LEDs) comes from
[xboxdrv](https://github.com/xboxdrv/xboxdrv)'s `chatpad.cpp`.

## Requirements (already installed on this PC)
- Python 3.12 (`C:\Program Files\Python312`) with `pyusb libusb-package vgamepad pystray pillow`
- ViGEm Bus Driver (for the virtual gamepad)

## Usage

| What | Command |
|---|---|
| Driver in a console | `python -m chatpad360` |
| Print keys instead of typing them | `python -m chatpad360 --learn` (add `--raw` for USB packets) |
| Tray app (no console) | `pythonw -m chatpad360.tray` |
| Start tray app at logon | `powershell -ExecutionPolicy Bypass -File tools\startup.ps1 install` (`uninstall` to undo) |
| Check every key's code against the keymap | `python tools\confirm_keys.py` |
| Logic tests (no hardware) | `python tests\test_chatpad.py` |

Run these from this folder. Only one program can hold the controller at a time, so exit the tray app before
running `confirm_keys.py` or the console driver. Tray log: `%LOCALAPPDATA%\chatpad360\chatpad360.log`.

**While WinUSB is installed, the gamepad only works while the driver is running.**

## Driver switching (elevated prompt)

```
python tools\driver_swap.py status    # which driver is the controller on
python tools\driver_swap.py winusb    # switch to WinUSB (needed by this driver)
python tools\driver_swap.py revert    # back to Microsoft's xusb22 - stock behaviour
```

`winusb` power-cycles the controller's USB port (`tools\cycle_port.py`) so no reboot is needed.
Manual undo also works: Device Manager -> the controller -> Uninstall device, then unplug/replug.

## Key behaviour (configurable in `chatpad360/keymap.json`)

- **Shift / Green / Orange held** -> applies to keys pressed meanwhile.
- **Tapped on its own** -> one-shot for the next key (LED lit). Tap Shift twice -> Caps Lock (letters only); tap again to clear.
- **Green / Orange layers** type the symbol printed on the key (Unicode, independent of your keyboard layout).
  Extras: Green+Left/Right = Home/End, Green+Backspace = Delete, Orange+Left/Right = Up/Down.
- **People key**: tap = Windows key; hold + key = Win+key (e.g. People+D shows the desktop).
- Keys auto-repeat when held (the chatpad itself has no repeat).

Limitation: like any `SendInput` tool, keystrokes don't reach windows running as administrator unless the
driver is also elevated.
