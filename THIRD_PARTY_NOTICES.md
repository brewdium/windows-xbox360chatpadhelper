# Third-party notices

The release exes bundle these open-source components. Thank you to their authors.

| Component | Used for | License |
|---|---|---|
| [Python](https://www.python.org/) | runtime | PSF License |
| [PyUSB](https://github.com/pyusb/pyusb) | USB access | BSD-3-Clause |
| [libusb](https://libusb.info/) via [libusb-package](https://github.com/pyocd/libusb-package) | USB access (WinUSB backend) | LGPL-2.1 (libusb), Apache-2.0 (libusb-package) |
| [vgamepad](https://github.com/yannbouteiller/vgamepad) | virtual Xbox 360 controller | MIT |
| [ViGEmClient / ViGEmBus installer](https://github.com/nefarius/ViGEmBus) | virtual gamepad driver (bundled installer, installed only if missing) | BSD-3-Clause |
| [pystray](https://github.com/moses-palmer/pystray) | tray icon | LGPL-3.0 |
| [Pillow](https://python-pillow.org/) | tray icon drawing | MIT-CMU |
| [pywin32](https://github.com/mhammond/pywin32) | Windows service / session APIs | PSF License |
| [PyInstaller](https://pyinstaller.org/) bootloader | packaging | GPL-2.0 with bootloader exception |

LGPL components are used unmodified. To use a modified version, run the project from source
(`python -m chatpad360`) with your own build of that component installed.

## Prior work we learned from (no code included)

- The chatpad protocol (init sequence, keep-alive, key codes, LED values) was learned from
  [xboxdrv](https://github.com/xboxdrv/xboxdrv) by Ingo Ruhnke (GPL-3.0): `src/chatpad.cpp`, `src/chatpad.hpp`
  and its protocol notes. Everything here was written independently; no xboxdrv code is included.
- Earlier chatpad and controller projects consulted while researching:
  [xbox360wirelesschatpad](https://www.github.com/Kytech/xbox360wirelesschatpad) (Windows, wireless) and
  [computerquip's libusb gist](https://gist.github.com/computerquip/efc53e7bd010f2e8e75f) (wired, libusb).
