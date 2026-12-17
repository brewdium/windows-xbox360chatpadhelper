"""Where things live, both when running from source and as a PyInstaller exe."""
import os
import sys

FROZEN = getattr(sys, "frozen", False)
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
# Read-only resources bundled with the program (default keymap, icon).
RESOURCE_DIR = os.path.join(sys._MEIPASS, "chatpad360") if FROZEN else PKG_DIR  # type: ignore[attr-defined]
DEFAULT_KEYMAP = os.path.join(RESOURCE_DIR, "keymap.json")
ICON_FILE = os.path.join(RESOURCE_DIR, "chatpad360.ico")

# Installed layout.
INSTALL_DIR = os.path.join(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\Program Files")), "Chatpad360")
DATA_DIR = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Chatpad360")
INSTALLED_KEYMAP = os.path.join(DATA_DIR, "keymap.json")
LOG_DIR = os.path.join(DATA_DIR, "logs")
USER_LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Chatpad360")

CONSOLE_EXE = "chatpad360.exe"      # console build: install, uninstall, run, learn, ...
WINDOWED_EXE = "chatpad360w.exe"    # windowed build: tray, service, worker


def keymap_path():
    """The keymap in use: the installed (user-editable) one if present, else the bundled default."""
    return INSTALLED_KEYMAP if os.path.exists(INSTALLED_KEYMAP) else DEFAULT_KEYMAP


def self_command(windowed, *args):
    """Command line that re-runs this program with the given subcommand."""
    if FROZEN:
        exe = os.path.join(os.path.dirname(sys.executable), WINDOWED_EXE if windowed else CONSOLE_EXE)
        return [exe, *args]
    py = sys.executable
    if windowed:
        py = os.path.join(os.path.dirname(py), "pythonw.exe")
    return [py, "-m", "chatpad360", *args]


def source_root():
    """Repository root when running from source (used as working directory)."""
    return os.path.dirname(PKG_DIR)
