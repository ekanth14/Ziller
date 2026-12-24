"""The link between the paired phone and this PC. It only connects outwards, to a public message service that sees sealed
text. Commands are checked here and again by the dashboard (cryptoscope/auth/phone.py). Started by scripts/phone_link.py."""
from __future__ import annotations

import os

_NAME = "Local\\ZILLERS-phone-link"
_held = None


def _kernel():
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel, ctypes.get_last_error


def only_one() -> bool:
    """True for the first program that asks; it counts as running until it ends."""
    global _held
    if os.name != "nt":
        return True
    kernel, last_error = _kernel()
    _held = kernel.CreateMutexW(None, False, _NAME)
    return last_error() != 183                                  # ERROR_ALREADY_EXISTS


def running() -> bool:
    """Whether the program that waits for the phone runs in this Windows session (unknown elsewhere: assume yes)."""
    if os.name != "nt":
        return True
    kernel, _ = _kernel()
    handle = kernel.OpenMutexW(0x00100000, False, _NAME)        # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
    return bool(handle)
