"""Tiny logger: timestamped lines to stdout, which may be redirected to a log file."""
import os
import sys
import threading
import time

_lock = threading.Lock()


def log(*a):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    with _lock:
        try:
            print(line, flush=True)
        except Exception:
            pass


def to_file(path, max_bytes=1_000_000):
    """Send stdout/stderr to a log file (rotated once at max_bytes). Used by windowed modes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".old")
    except OSError:
        pass
    f = open(path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f
    return f
