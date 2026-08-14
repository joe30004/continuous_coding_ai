import os
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class OwnedProcessIdentifiers:
    pid: int
    process_group_id: str | None
    job_id: str | None


@dataclass
class OwnedProcess:
    process: subprocess.Popen[bytes]
    identifiers: OwnedProcessIdentifiers
    _job_handle: Any | None = field(default=None, repr=False)

    def close_stdin(self) -> None:
        pipe = self.process.stdin
        if pipe is None or pipe.closed:
            return
        try:
            pipe.close()
        except OSError:
            pass

    def request_termination(self) -> str:
        if self.tree_has_exited():
            return "already_exited"
        try:
            if os.name == "nt":
                # CTRL_BREAK is best effort for native console processes. The Job
                # Object remains the authoritative tree-wide termination boundary.
                self.process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(self.process.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError) as exc:
            if self.tree_has_exited():
                return "already_exited"
            return f"terminate_failed: {exc}"
        return "terminate_requested"

    def force_kill(self) -> str:
        if self.tree_has_exited():
            return "already_exited"
        try:
            if os.name == "nt":
                if self._job_handle is None:
                    return "force_kill_failed: owned job unavailable"
                _terminate_job(self._job_handle)
            else:
                os.killpg(self.process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError) as exc:
            if self.tree_has_exited():
                return "already_exited"
            return f"force_kill_failed: {exc}"
        return "force_kill_requested"

    def tree_has_exited(self) -> bool:
        if self._job_handle is not None:
            if _active_job_processes(self._job_handle) != 0:
                return False
            try:
                self.process.wait(timeout=0)
            except subprocess.TimeoutExpired:
                return False
            return True
        if self.process.poll() is None:
            return False
        if os.name == "nt":
            return True
        try:
            os.killpg(self.process.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def close(self) -> None:
        if self._job_handle is not None:
            _close_job(self._job_handle)
            self._job_handle = None
        for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
            if pipe is not None and not pipe.closed:
                try:
                    pipe.close()
                except OSError:
                    pass
        if os.name == "nt":
            handle = getattr(self.process, "_handle", None)
            if handle is not None:
                try:
                    handle.Close()
                except (AttributeError, OSError):
                    pass
                self.process._handle = None


def spawn_owned_process(argv: tuple[str, ...], *, cwd: Path) -> OwnedProcess:
    creationflags = 0
    popen_kwargs: dict[str, object] = {}
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000004
    else:
        popen_kwargs["start_new_session"] = True

    process = subprocess.Popen(
        list(argv),
        cwd=str(cwd),
        shell=False,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
        **popen_kwargs,
    )
    job_handle = None
    try:
        job_handle = _create_kill_on_close_job(process) if os.name == "nt" else None
        if os.name == "nt":
            if job_handle is None:
                raise OSError("failed to assign process to an owned Windows Job Object")
            _resume_process(process)
    except Exception:
        if job_handle is not None:
            try:
                _terminate_job(job_handle)
            finally:
                _close_job(job_handle)
        else:
            process.kill()
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()
        raise
    identifiers = OwnedProcessIdentifiers(
        pid=process.pid,
        process_group_id=str(process.pid),
        job_id=str(int(job_handle)) if job_handle is not None else None,
    )
    return OwnedProcess(process=process, identifiers=identifiers, _job_handle=job_handle)


def _resume_process(process: subprocess.Popen[bytes]) -> None:
    import ctypes
    from ctypes import wintypes

    class ThreadEntry32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", wintypes.LONG),
            ("tpDeltaPri", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(ThreadEntry32))
    kernel32.Thread32First.restype = wintypes.BOOL
    kernel32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(ThreadEntry32))
    kernel32.Thread32Next.restype = wintypes.BOOL
    kernel32.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)
    invalid_handle = ctypes.c_void_p(-1).value
    if snapshot == invalid_handle:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    entry = ThreadEntry32()
    entry.dwSize = ctypes.sizeof(entry)
    resumed = False
    try:
        success = kernel32.Thread32First(snapshot, ctypes.byref(entry))
        while success:
            if int(entry.th32OwnerProcessID) == process.pid:
                thread = kernel32.OpenThread(0x0002, False, entry.th32ThreadID)
                if thread:
                    try:
                        result = kernel32.ResumeThread(thread)
                        if result != 0xFFFFFFFF:
                            resumed = True
                            break
                    finally:
                        kernel32.CloseHandle(thread)
            success = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    if not resumed:
        raise OSError(ctypes.get_last_error(), "failed to resume owned process")


def _create_kill_on_close_job(process: subprocess.Popen[bytes]) -> Any | None:
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    job_handle = kernel32.CreateJobObjectW(None, None)
    if not job_handle:
        return None
    information = ExtendedLimitInformation()
    information.BasicLimitInformation.LimitFlags = 0x00002000
    configured = kernel32.SetInformationJobObject(
        job_handle,
        9,
        ctypes.byref(information),
        ctypes.sizeof(information),
    )
    assigned = configured and kernel32.AssignProcessToJobObject(job_handle, process._handle)
    if not assigned:
        kernel32.CloseHandle(job_handle)
        return None
    return job_handle


def _terminate_job(job_handle: Any) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    if not kernel32.TerminateJobObject(job_handle, 1):
        raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")


def _active_job_processes(job_handle: Any) -> int:
    import ctypes
    from ctypes import wintypes

    class BasicAccountingInformation(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    information = BasicAccountingInformation()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    if not kernel32.QueryInformationJobObject(
        job_handle,
        1,
        ctypes.byref(information),
        ctypes.sizeof(information),
        None,
    ):
        raise OSError(ctypes.get_last_error(), "QueryInformationJobObject failed")
    return int(information.ActiveProcesses)


def _close_job(job_handle: Any) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle(job_handle)
