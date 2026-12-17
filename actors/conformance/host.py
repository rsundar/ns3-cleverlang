"""Run a copied package in isolation with only the declared input tape."""
from contextlib import contextmanager
import shutil
import subprocess
import sys
import tempfile
import threading


def copy_package(src, dst):
    dst.mkdir(parents=True)
    for name in ("clever.toml", "verification.md"):
        shutil.copy2(src / name, dst / name)
    for name in ("src", "conformance", "example"):
        shutil.copytree(src / name, dst / name, ignore=shutil.ignore_patterns("__pycache__", "out"))


@contextmanager
def competing_interpreter():
    """Apply CPU and GIL pressure only in the parent, never in the worker."""
    started = threading.Event()
    stop = threading.Event()

    def compete():
        value = 1
        started.set()
        while not stop.is_set():
            value = (value * 1664525 + 1013904223) & 0xffffffff

    original = sys.getswitchinterval()
    thread = threading.Thread(target=compete)
    thread.start()
    try:
        started.wait()
        sys.setswitchinterval(0.015)
        yield
    finally:
        stop.set()
        thread.join()
        sys.setswitchinterval(original)


def execute(binary, tape):
    # No synchronous Python callbacks, pipe backpressure or sleeps. Even a
    # stopped parent leaves the child with the complete finite input.
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
        source.write(tape)
        source.seek(0)
        subprocess.run([binary], stdin=source, stdout=output, check=True, timeout=30)
        output.seek(0)
        return output.read()
