"""Build the release: run the tests (80% coverage required), build both exes with PyInstaller, and zip them.

    python build.py               -> dist/chatpad360.exe, dist/chatpad360w.exe, dist/Chatpad360-<version>.zip
    python build.py --skip-tests  -> build only (CI runs the tests as their own step first)
Used both locally and by .github/workflows/build.yml. Needs requirements-dev.txt for the tests.
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from chatpad360 import __version__  # noqa: E402

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({v}, 0), prodvers=({v}, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'windows-xbox360chatpadhelper contributors'),
      StringStruct('FileDescription', 'Xbox 360 Chatpad helper'),
      StringStruct('FileVersion', '{s}'),
      StringStruct('InternalName', 'chatpad360'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', 'chatpad360.exe'),
      StringStruct('ProductName', 'Xbox 360 Chatpad helper'),
      StringStruct('ProductVersion', '{s}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main():
    os.chdir(ROOT)
    if "--skip-tests" not in sys.argv:
        print("== tests (coverage must be at least 80%, see pyproject.toml)")
        subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True)

    parts = [int(x) for x in __version__.split(".")[:3]] + [0]
    with open("version_info.txt", "w", encoding="utf-8") as f:
        f.write(VERSION_INFO.format(v=", ".join(map(str, parts[:3])), s=__version__))

    print("== pyinstaller")
    shutil.rmtree("build", ignore_errors=True)
    shutil.rmtree("dist", ignore_errors=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "chatpad360.spec"], check=True)
    os.remove("version_info.txt")

    print("== zip")
    name = f"Chatpad360-{__version__}"
    zpath = os.path.join("dist", name + ".zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in ("dist/chatpad360.exe", "dist/chatpad360w.exe"):
            z.write(f, f"{name}/{os.path.basename(f)}")
        for f in ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
            z.write(f, f"{name}/{f}")
        z.write("chatpad360/keymap.json", f"{name}/keymap-default.json")
    print("built", zpath)


if __name__ == "__main__":
    main()
