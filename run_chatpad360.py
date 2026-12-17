"""Entry point used by PyInstaller (the exe builds). From source, use: python -m chatpad360"""
import sys

from chatpad360.cli import main

sys.exit(main())
