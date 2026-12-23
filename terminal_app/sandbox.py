"""Start a program inside a Windows AppContainer, the sandbox of Microsoft Store apps.

What Windows itself then blocks: every file that was not opened to this container (so all of the person's files, and
ZILLERS' records and keys), localhost, the home network, other programs' windows and memory. What it may do: read its own
program folder, write one folder, and connect to the internet. A job object limits it to one process and some memory, and
ends it together with its owner. If any step fails nothing is started: there is no way to run without the sandbox.
"""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as W
import msvcrt
import os
import subprocess
from pathlib import Path
from typing import Optional, Sequence, Tuple

INTERNET_CLIENT = "S-1-15-3-1"             # the only capability: outgoing internet, not the home network or localhost
MEMORY = 600 * 1024 * 1024
KEEP_ENV = ("LOCALAPPDATA", "SYSTEMROOT")  # Windows points LOCALAPPDATA into the container; nothing else is passed on
NO_WINDOW = 0x08000000

_user, _kernel, _adv = (C.WinDLL(n, use_last_error=True) for n in ("userenv", "kernel32", "advapi32"))


class SandboxError(RuntimeError):
    """The sandbox could not be set up, so nothing was started."""


class _SidAttr(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("attributes", W.DWORD)]


class _Capabilities(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("list", C.POINTER(_SidAttr)), ("count", W.DWORD), ("reserved", W.DWORD)]


class _Security(C.Structure):
    _fields_ = [("size", W.DWORD), ("descriptor", C.c_void_p), ("inherit", W.BOOL)]


class _Startup(C.Structure):
    _fields_ = [("size", W.DWORD), ("r1", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR),
                ("place", W.DWORD * 7), ("flags", W.DWORD), ("show", W.WORD), ("r2", W.WORD), ("r3", C.c_void_p),
                ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE), ("attributes", C.c_void_p)]


class _Process(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class _JobLimits(C.Structure):
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", W.DWORD), ("min_set", C.c_size_t),
                ("max_set", C.c_size_t), ("processes", W.DWORD), ("affinity", C.c_size_t), ("priority", W.DWORD),
                ("scheduling", W.DWORD), ("io", C.c_uint64 * 6), ("process_memory", C.c_size_t),
                ("job_memory", C.c_size_t), ("peak_process", C.c_size_t), ("peak_job", C.c_size_t)]


_kernel.CreateJobObjectW.restype = W.HANDLE
_kernel.CreateJobObjectW.argtypes = [C.c_void_p, W.LPCWSTR]
_kernel.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
_kernel.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
_kernel.InitializeProcThreadAttributeList.argtypes = [C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)]
_kernel.UpdateProcThreadAttribute.argtypes = [C.c_void_p, W.DWORD, C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p]
_kernel.DeleteProcThreadAttributeList.argtypes = [C.c_void_p]
_kernel.LocalFree.argtypes = [C.c_void_p]
_adv.FreeSid.argtypes = [C.c_void_p]
for _f in ("CloseHandle", "ResumeThread"):
    getattr(_kernel, _f).argtypes = [W.HANDLE]
for _f in ("TerminateProcess", "WaitForSingleObject"):
    getattr(_kernel, _f).argtypes = [W.HANDLE, W.DWORD]
_adv.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
_adv.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]


def _need(result, step: str) -> None:
    if not result:
        raise SandboxError(f"{step} failed (Windows error {C.get_last_error()})")


def _container(name: str) -> Tuple[C.c_void_p, str]:
    """The container's identity, as a handle and as text. It is made on the first start."""
    sid = C.c_void_p()
    code = _user.CreateAppContainerProfile(C.c_wchar_p(name), C.c_wchar_p(name), C.c_wchar_p("ZILLERS Terminal engine"),
                                           None, 0, C.byref(sid)) & 0xFFFFFFFF
    if code == 0x800700B7:                                                 # it exists from an earlier start
        code = _user.DeriveAppContainerSidFromAppContainerName(C.c_wchar_p(name), C.byref(sid)) & 0xFFFFFFFF
    if code or not sid:
        raise SandboxError(f"making the sandbox failed (Windows error {code:#x})")
    text = W.LPWSTR()
    _need(_adv.ConvertSidToStringSidW(sid, C.byref(text)), "reading the sandbox's name")
    value = text.value
    _kernel.LocalFree(text)
    return sid, value


def forget(name: str) -> None:
    """Remove a container's registration (used by the tests and when the app is removed)."""
    _user.DeleteAppContainerProfile(C.c_wchar_p(name))


def _open_folder(folder: Path, sid: str, rights: str) -> None:
    """Give this one container, and nobody else, access to one folder of the app."""
    done = subprocess.run([str(Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"), str(folder), "/grant:r",
                           f"*{sid}:(OI)(CI)({rights})", "/T", "/Q"], capture_output=True, creationflags=NO_WINDOW)
    if done.returncode:
        raise SandboxError(f"opening the app's own folder to the sandbox failed (icacls {done.returncode})")


def is_contained(process: int) -> bool:
    """Ask Windows whether a running process really is inside an AppContainer."""
    token, answer, size = W.HANDLE(), W.DWORD(0), W.DWORD()
    if not _adv.OpenProcessToken(process, 0x0008, C.byref(token)):
        return False
    try:
        ok = _adv.GetTokenInformation(token, 29, C.byref(answer), C.sizeof(answer), C.byref(size))
        return bool(ok and answer.value)
    finally:
        _kernel.CloseHandle(token)


class Sandbox:
    """One contained process with two private pipes: `tx` to write to it, `rx` to read from it."""

    def __init__(self, exe: Path, args: Sequence[object], writes: Path, reads: Optional[Path] = None,
                 name: str = "ZILLERS.Terminal"):
        self._job = self._process = None
        self.tx = self.rx = None
        sid, text = _container(name)
        try:
            if reads:
                _open_folder(reads, text, "RX")
            _open_folder(writes, text, "M")
            self._start(Path(exe), args, sid)
        except BaseException:
            self.stop()
            raise
        finally:
            _adv.FreeSid(sid)

    def _start(self, exe: Path, args: Sequence[object], sid: C.c_void_p) -> None:
        self._job = W.HANDLE(_kernel.CreateJobObjectW(None, None))
        _need(self._job, "limiting the sandbox")
        # ends with its owner | memory limit | one process only
        limits = _JobLimits(flags=0x2000 | 0x200 | 0x8, processes=1, job_memory=MEMORY)
        _need(_kernel.SetInformationJobObject(self._job, 9, C.byref(limits), C.sizeof(limits)), "limiting the sandbox")

        capability = C.c_void_p()
        _need(_adv.ConvertStringSidToSidW(C.c_wchar_p(INTERNET_CLIENT), C.byref(capability)), "allowing internet access")
        ends = [W.HANDLE() for _ in range(4)]                              # its input, our writer, our reader, its output
        attributes = None
        try:
            allowed = (_SidAttr * 1)(_SidAttr(capability, 4))
            security = _Capabilities(sid, allowed, 1, 0)
            inherit = _Security(C.sizeof(_Security), None, True)
            its_in, our_tx, our_rx, its_out = ends
            _need(_kernel.CreatePipe(C.byref(its_in), C.byref(our_tx), C.byref(inherit), 0), "making a pipe")
            _need(_kernel.CreatePipe(C.byref(our_rx), C.byref(its_out), C.byref(inherit), 0), "making a pipe")
            for mine in (our_tx, our_rx):
                _need(_kernel.SetHandleInformation(mine, 1, 0), "making a pipe")

            size = C.c_size_t()
            _kernel.InitializeProcThreadAttributeList(None, 2, 0, C.byref(size))
            attributes = C.create_string_buffer(size.value)
            _need(_kernel.InitializeProcThreadAttributeList(attributes, 2, 0, C.byref(size)), "preparing the sandbox")
            _need(_kernel.UpdateProcThreadAttribute(attributes, 0, 0x20009, C.byref(security), C.sizeof(security), None, None),
                  "preparing the sandbox")
            shared = (W.HANDLE * 2)(its_in, its_out)                       # no other open file or pipe is passed on
            _need(_kernel.UpdateProcThreadAttribute(attributes, 0, 0x20002, shared, C.sizeof(shared), None, None),
                  "preparing the sandbox")

            start = _Startup(size=C.sizeof(_Startup), flags=0x100, stdin=its_in, stdout=its_out, stderr=its_out,
                             attributes=C.cast(attributes, C.c_void_p))
            env = C.create_unicode_buffer("".join(f"{k}={os.environ[k]}\0" for k in KEEP_ENV if k in os.environ) + "\0")
            line = C.create_unicode_buffer(subprocess.list2cmdline([str(exe), *map(str, args)]))
            made = _Process()
            # extended start data | unicode environment | no console window | suspended until its limits are on
            _need(_kernel.CreateProcessW(C.c_wchar_p(str(exe)), line, None, None, True, 0x80000 | 0x400 | NO_WINDOW | 0x4,
                                         env, C.c_wchar_p(str(exe.parent)), C.byref(start), C.byref(made)),
                  "starting the engine")
            self._process, self.pid = W.HANDLE(made.process), made.pid
            try:
                _need(_kernel.AssignProcessToJobObject(self._job, self._process), "limiting the sandbox")
                if not is_contained(self._process):
                    raise SandboxError("Windows did not put the engine in its sandbox")
                self.tx = os.fdopen(msvcrt.open_osfhandle(our_tx.value, 0), "w", encoding="utf-8", newline="\n")
                our_tx.value = None
                self.rx = os.fdopen(msvcrt.open_osfhandle(our_rx.value, os.O_RDONLY), "r", encoding="utf-8", errors="replace")
                our_rx.value = None
                _kernel.ResumeThread(made.thread)
            except BaseException:
                _kernel.TerminateProcess(self._process, 1)
                raise
            finally:
                _kernel.CloseHandle(made.thread)
        finally:
            for h in ends:
                if h.value:
                    _kernel.CloseHandle(h)
            if attributes is not None:
                _kernel.DeleteProcThreadAttributeList(attributes)
            _kernel.LocalFree(capability)

    def running(self) -> bool:
        return bool(self._process) and _kernel.WaitForSingleObject(self._process, 0) == 0x102

    def stop(self) -> None:
        """End it now. Safe to call twice."""
        if self._process:
            _kernel.TerminateProcess(self._process, 0)
            _kernel.WaitForSingleObject(self._process, 3000)
            _kernel.CloseHandle(self._process)
        if self._job:
            _kernel.CloseHandle(self._job)
        self._process = self._job = None
