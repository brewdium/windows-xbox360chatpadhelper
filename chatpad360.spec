# PyInstaller spec: builds two single-file exes from the same code.
#   chatpad360.exe   console  - install / uninstall / status / run / learn / ...
#   chatpad360w.exe  windowed - tray / service / worker (no console window)
# Build:  pyinstaller --noconfirm chatpad360.spec
from PyInstaller.utils.hooks import collect_all

datas = [("chatpad360/keymap.json", "chatpad360"), ("chatpad360/chatpad360.ico", "chatpad360")]
binaries, hiddenimports = [], ["pystray._win32", "win32timezone"]
for pkg in ("vgamepad", "libusb_package"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(["run_chatpad360.py"], pathex=["."], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["tkinter", "unittest", "pydoc"], noarchive=False)
pyz = PYZ(a.pure)


def exe(name, console):
    return EXE(pyz, a.scripts, a.binaries, a.datas, [], name=name, console=console, icon="chatpad360/chatpad360.ico",
               version="version_info.txt", upx=False, strip=False, debug=False, bootloader_ignore_signals=False,
               runtime_tmpdir=None)


exe("chatpad360", True)
exe("chatpad360w", False)
