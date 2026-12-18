# 🎮⌨️ Xbox 360 Chatpad Helper for Windows

**Use the Xbox 360 Chatpad as a real keyboard on Windows, with a wired Xbox 360 controller.**

[![Build](https://github.com/brewdium/windows-xbox360chatpadhelper/actions/workflows/build.yml/badge.svg)](https://github.com/brewdium/windows-xbox360chatpadhelper/actions/workflows/build.yml)
[![Latest release](https://img.shields.io/github/v/release/brewdium/windows-xbox360chatpadhelper)](https://github.com/brewdium/windows-xbox360chatpadhelper/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![Chatpad shortcuts cheat sheet: the hidden chatpad shortcuts and the mouse-mode buttons](docs/chatpad-cheat-sheet.jpg)

<sub>🖼️ Cheat sheet of every shortcut that isn't printed on the keys. [Open full size](docs/chatpad-cheat-sheet.jpg) to use it as a desktop background.</sub>

---

## ✨ What it does

- ⌨️ **Chatpad → keyboard.** Every key types, including the **green** and **orange** symbols printed on the keys.
- 🎮 **The controller keeps working in games.** It still shows up as a normal Xbox 360 controller, with rumble.
- 🖱️ **Mouse mode.** Steer the mouse pointer with the sticks, and use the buttons for Enter, Ctrl, Alt, Esc, Tab, arrows, middle click, task view, show desktop and Ctrl + Alt + Del. Hold **Green + Orange** to switch.
- 🔐 **Works from the moment Windows starts.** Type your password on the sign-in screen, answer UAC prompts and use admin windows.
- 💡 **The chatpad lights work.** The Shift, Green, Orange and People lights show which modifier is active, and the backlight glows while you type.

> [!NOTE]
> **Wired controllers only.** The wireless controller + receiver is a different device and isn't supported.

---

## 🚀 Install (2 minutes)

| Step | What to do |
|:---:|---|
| **1** | Plug in your wired Xbox 360 controller with the chatpad attached. |
| **2** | Download **`Chatpad360-0.2.2.zip`** (the latest version) from [**Releases**](https://github.com/brewdium/windows-xbox360chatpadhelper/releases/latest) and unzip it anywhere. |
| **3** | Double-click **`chatpad360.exe`** and press **Enter** to install. Say **Yes** when Windows asks for permission. |
| ✅ | Done! Start typing on the chatpad. A keyboard icon appears near the clock. |

> [!TIP]
> **Windows may warn "Windows protected your PC".** The exe isn't code-signed, which costs money every year.
> Click **More info → Run anyway**. Or [build it yourself](#-build-from-source) from the source code.

<details>
<summary><b>What does the installer change on my PC?</b></summary>

<br>

| Change | Why |
|---|---|
| Puts the controller on Microsoft's **WinUSB** driver | Windows' normal Xbox driver hides the chatpad. WinUSB lets this program read it. |
| Installs the **ViGEm Bus** driver (only if it's missing) | Creates the virtual Xbox 360 controller that games see. |
| Adds a **background task** that starts at boot (runs as SYSTEM) | So the chatpad also works on the sign-in screen, the lock screen and UAC prompts. |
| Copies the program to `C:\Program Files\Chatpad360` | |
| Saves settings in `C:\ProgramData\Chatpad360` | Your keymap and logs. |
| Allows background services to send **Ctrl + Alt + Del** (a Windows policy, only if it's off) | So the Start button can press Ctrl + Alt + Del in mouse mode. Windows ignores a faked one otherwise. |

**Nothing is written to the controller.** It still works normally on an Xbox or on another PC.
Uninstalling undoes every change on this list except ViGEm Bus, which other apps also use.

</details>

---

## ⌨️ Using the chatpad

| Do this | And you get |
|---|---|
| Press a key | The letter or number on the key |
| **Hold** Shift / Green / Orange + a key | Capital letter / green symbol / orange symbol |
| **Tap** Shift / Green / Orange, then a key | The same, for one key only (the modifier's light stays on until then) |
| **Tap Shift twice** | Caps Lock (tap once more to turn it off) |
| **Tap People** | Windows key (opens Start) |
| **Hold People** + a key | Windows shortcut, e.g. People + D = show desktop |
| Green + ◀ / ▶ | Home / End |
| Green + Backspace | Delete |
| Orange + ◀ / ▶ | ▲ Up / ▼ Down |
| Green + 1 … 9, 0 | F1 … F9, F10 |
| Hold any key | It repeats, like a normal keyboard |

---

## 🖱️ Mouse mode

**Hold Green + Orange together** to switch mouse mode on. Do it again to switch it off.
The ring of light on the controller spins while mouse mode is on.

| Control | Does |
|---|---|
| 🕹️ Left stick | Moves the mouse pointer |
| 🕹️ **Click the left stick** | **Task view** (Win + Tab): see all your windows |
| 🕹️ Right stick | Scrolls up / down / left / right |
| **RB** | Left click |
| **LB** | Right click |
| **LT** (pull) | **Show desktop** (Win + D), like clicking the far right of the taskbar. Pull again to bring the windows back |
| 🟢 **A** | **Enter** |
| ✖️ **X** | **Ctrl**, e.g. X + C on the chatpad = copy |
| 🟡 **Y** | **Alt**, e.g. Y + Back = switch windows |
| 🔴 **B** | **Esc** |
| ⬅️ **Back** | **Tab** |
| ▶️ **Start** | **Ctrl + Alt + Del** |
| ✚ **D-pad** | Arrow keys ▲ ▼ ◀ ▶ |
| 🕹️ **Click the right stick** | Middle click (open a link in a new tab, close a tab) |

- Every button acts like the real key: press and hold it as long as you like (great for keyboard games), and B, Back and the D-pad repeat when held.
- While mouse mode is on, games don't see the gamepad, so nothing in a game moves by accident.
- The chatpad still types as normal.
- To change the pointer speed, scroll speed or deadzone, see [Customise](#-customise).

---

## 🟢 The tray icon

Right-click the keyboard icon near the clock to switch mouse mode, pause typing, edit the keymap or open the logs.

| Icon colour | Meaning |
|:---:|---|
| 🟢 Green | Connected, gamepad mode |
| 🔵 Blue | Connected, mouse mode |
| 🟡 Yellow | Waiting for the controller (plug it in) |
| ⚪ Grey | Chatpad typing paused |

---

## 🛠️ Customise

All settings are in one file: **`C:\ProgramData\Chatpad360\keymap.json`**.
To change them:

1. Tray icon → **Edit keymap**, and save your changes.
2. Tray icon → **Reload keymap**.

| Section | What it controls |
|---|---|
| `green`, `orange` | What each key types with Green / Orange. Use text like `"!"`, or a key like `"vk:home"`. |
| `base` | What each key does normally |
| `people_key` | What the People key sends (default `lwin` = Windows key) |
| `mouse` | `pointer_speed`, `scroll_speed`, `deadzone`, `curve`, `smooth_scroll`, and `buttons`: which key each controller button sends in mouse mode |
| `options` | Key repeat timing, tap-to-latch, double-tap Caps Lock, and whether to create the virtual gamepad |

---

## 🧰 Commands

Run these in a terminal from `C:\Program Files\Chatpad360`, or from the unzipped folder.

| Command | Does |
|---|---|
| `chatpad360 status` | Shows what's installed, running and connected |
| `chatpad360 mouse` | Toggles mouse mode |
| `chatpad360 pause` / `resume` | Pauses / resumes chatpad typing |
| `chatpad360 stop` / `start` | Stops / starts the background service |
| `chatpad360 learn` | Prints what each chatpad key sends, without typing anything |
| `chatpad360 confirm-keys` | Guided test of every key |
| `chatpad360 run` | Portable mode: runs in this window without installing |
| `chatpad360 uninstall` | Removes everything and gives the controller back to Windows |

---

## 🗑️ Uninstall

```
chatpad360 uninstall
```

Or run `chatpad360.exe` again and choose uninstall. Your controller goes straight back to Windows' normal Xbox driver.

---

## ❓ Troubleshooting

<details>
<summary><b>The gamepad stopped working in games</b></summary>

<br>

While this program is installed, the controller only works as a gamepad while the background service is running.

- Run `chatpad360 status`.
- If the driver isn't running, run `chatpad360 start`.
- To go back to stock Windows, run `chatpad360 uninstall`.

</details>

<details>
<summary><b>The chatpad doesn't type</b></summary>

<br>

1. Run `chatpad360 status`. It should say `connected`.
2. Push the chatpad firmly into the controller. It should say "chatpad attached" in the log (tray → **Open log folder** → `worker.log`).
3. Run `chatpad360 stop`, then `chatpad360 learn`, and press some keys. If nothing prints, the chatpad isn't talking to the controller.
4. When you're done, run `chatpad360 start`.

</details>

<details>
<summary><b>Some keys type the wrong symbol</b></summary>

<br>

Chatpads were sold with different regional layouts. Edit the `green` and `orange` sections of the keymap to match what's printed on your keys.

</details>

<details>
<summary><b>"Windows protected your PC" / antivirus warning</b></summary>

<br>

The exe is built automatically by GitHub from this source code, but it isn't code-signed, so Windows doesn't recognise it.
Click **More info → Run anyway**, or build it yourself.

</details>

---

## 🔧 How it works

```mermaid
flowchart LR
    C[Xbox 360 controller<br/>+ chatpad] -- USB / WinUSB --> W[chatpad360 worker]
    W -- keystrokes / mouse --> Win[Windows<br/>incl. sign-in screen]
    W -- gamepad --> V[ViGEm virtual<br/>Xbox 360 controller] --> G[Games]
    G -- rumble --> W
    T[Tray icon] <-- status / commands --> W
```

- **Why WinUSB?** Windows' Xbox driver (`xusb22`) only passes the gamepad through. The chatpad talks on a USB channel that driver never exposes.
- **Where the chatpad protocol comes from:** the start-up sequence, keep-alive, key codes and light commands were figured out by the Linux project [xboxdrv](https://github.com/xboxdrv/xboxdrv).

---

## 🏗️ Build from source

You need [Python 3.12](https://www.python.org/downloads/) on Windows.

```powershell
$env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = "true"   # optional: stops pip from launching the ViGEm Bus installer
pip install -r requirements.txt -r requirements-build.txt -r requirements-dev.txt
python -m pytest             # run the tests (no controller needed)
python build.py              # runs the tests, then builds dist\chatpad360.exe, dist\chatpad360w.exe and the zip
python -m chatpad360 run     # or run straight from source without building
```

> [!NOTE]
> **Tests:** the pytest suite needs no controller and is safe to run on a PC that has the helper installed (it never types,
> touches the registry or changes drivers). The build fails if test coverage drops below **80%**.

Every push is built by GitHub Actions. Pushing a tag like `v1.2.3` publishes a release.

---

## 🙏 Credits

This project stands on the shoulders of other people's open-source work. Thank you!

### 📚 Where we learned how the chatpad works

| Project | What it taught us |
|---|---|
| [**xboxdrv**](https://github.com/xboxdrv/xboxdrv) by Ingo Ruhnke | **The big one.** Its `chatpad.cpp`, `chatpad.hpp` and protocol notes are where the chatpad's start-up sequence, keep-alive, key codes and light commands come from. Without it this project wouldn't exist. (We re-wrote everything; no xboxdrv code is included.) |
| [xbox360wirelesschatpad](https://www.github.com/Kytech/xbox360wirelesschatpad) | Earlier Windows chatpad driver, for **wireless** controllers. Showed that this kind of driver was possible on Windows. |
| [computerquip's libusb gist](https://gist.github.com/computerquip/efc53e7bd010f2e8e75f) | A libusb sketch for the wired controller (`045E:028E`). Showed that talking to it directly over libusb works. |

### 🧩 What makes it work under the hood

| Component | What it does here |
|---|---|
| [**ViGEmBus**](https://github.com/nefarius/ViGEmBus) by Benjamin Höglinger-Stelzer (nefarius) | The driver that creates the virtual Xbox 360 controller games see |
| [**vgamepad**](https://github.com/yannbouteiller/vgamepad) by Yann Bouteiller | Python bindings for ViGEm (and the bundled ViGEmBus installer) |
| [**libusb**](https://libusb.info/) + [libusb-package](https://github.com/pyocd/libusb-package) | Talks to the controller over USB |
| [**PyUSB**](https://github.com/pyusb/pyusb) | Python interface to libusb |
| **WinUSB** (built into Windows) | Microsoft's generic USB driver, which lets us reach the chatpad |
| [pywin32](https://github.com/mhammond/pywin32) | Windows APIs for the background service |
| [pystray](https://github.com/moses-palmer/pystray) + [Pillow](https://python-pillow.org/) | The tray icon |
| [PyInstaller](https://pyinstaller.org/) | Packs everything into single exes |
| [Python](https://www.python.org/) | The language it's all written in |
| [GitHub Actions](https://github.com/features/actions) | Builds and publishes every release for free |

Licenses for everything bundled in the exes: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## 📜 License

**MIT licensed:** see [LICENSE](LICENSE). Use it, change it, share it.

*Not affiliated with or endorsed by Microsoft. Xbox and Xbox 360 are trademarks of Microsoft.*
