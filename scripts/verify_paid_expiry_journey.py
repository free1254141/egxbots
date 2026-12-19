"""Run the paid-expiry fixtures with a clean process and no outbound I/O."""

from pathlib import Path
import os
import subprocess
import sys


_ISOLATED_TEST = r"""
import os
from pathlib import Path
import socket
import sys
import unittest


def guard(event, args):
    if event.startswith("socket.") or event.startswith("subprocess.") or event in {
        "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.startfile/2",
        "ctypes.dlopen",
    }:
        raise PermissionError("External operation blocked by paid-expiry test runner")
    if event == "open" and args and isinstance(args[0], (str, bytes)):
        name = Path(os.fsdecode(args[0])).name.casefold()
        if name == ".env" or name.startswith(".env."):
            raise PermissionError("Environment file blocked by paid-expiry test runner")


sys.addaudithook(guard)
# Check the guard without attempting a connection or reading any credentials.
for operation in (
    lambda: socket.socket(),
    lambda: sys.audit("subprocess.Popen", "isolation-self-check"),
    lambda: sys.audit("open", ".env.isolation-self-check", "r", 0),
):
    try:
        operation()
    except PermissionError:
        continue
    raise RuntimeError("Paid-expiry test guard is not active")
print("Isolation verified: clean child, no sockets/subprocesses/.env access", flush=True)

root = Path.cwd()
sys.path.insert(0, str(root))
suite = unittest.defaultTestLoader.discover(
    str(root / "api" / "tests"),
    pattern="test_paid_expiry_*.py",
)
if suite.countTestCases() == 0:
    raise RuntimeError("No paid-expiry tests discovered")
raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
"""


def main():
    root = Path(__file__).resolve().parents[1]
    # Keep only OS and temporary-directory defaults needed by the test process.
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TMP", "TEMP", "TMPDIR")
        if key in os.environ
    }
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", _ISOLATED_TEST],
        cwd=root,
        env=env,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
