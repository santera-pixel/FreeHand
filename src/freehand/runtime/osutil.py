"""Cross-platform OS primitives for the runtime: file locking, atomic writes, process trees and shell invocation.

Standard library only, Python 3.9+ (copied into benchmark containers alongside agent.py).
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

IS_WINDOWS = os.name == "nt"

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
    _LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
    _ERROR_LOCK_VIOLATION = 33
    _ERROR_IO_PENDING = 997
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32.LockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_OVERLAPPED)
    ]
    _kernel32.LockFileEx.restype = wintypes.BOOL
    _kernel32.UnlockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_OVERLAPPED)
    ]
    _kernel32.UnlockFileEx.restype = wintypes.BOOL
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    _kernel32.GetStdHandle.restype = wintypes.HANDLE
    _kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetConsoleMode.restype = wintypes.BOOL
    _kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.SetConsoleMode.restype = wintypes.BOOL
    _STD_OUTPUT_HANDLE = 0xFFFFFFF5
    _STD_ERROR_HANDLE = 0xFFFFFFF4
    _ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def enable_windows_console() -> None:
    """Enable UTF-8 stdio and ANSI/VT escape processing on Windows consoles (no-op on POSIX or redirected streams)."""
    if not IS_WINDOWS:
        return
    import sys
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    for std_id in (_STD_OUTPUT_HANDLE, _STD_ERROR_HANDLE):
        handle = _kernel32.GetStdHandle(std_id)
        if not handle or handle == wintypes.HANDLE(-1).value:
            continue
        mode = wintypes.DWORD()
        if _kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            _kernel32.SetConsoleMode(handle, mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING)


# ---- paths -------------------------------------------------------------------------------------------------------- #
def select_ready(
    read_fds: Any = (),
    write_fds: Any = (),
    timeout: float | None = None,
) -> tuple[list[int], list[int]]:
    """Portable readiness probe.

    POSIX asks select(). Windows select() only accepts sockets (a pipe raises WinError 10038), so writability is
    reported optimistically and the caller retries the write on BlockingIOError; readability there comes from a
    reader thread instead, never from this function.
    """
    if not IS_WINDOWS:
        readable, writable, _ = select.select(list(read_fds), list(write_fds), [], timeout)
        return list(readable), list(writable)
    if write_fds and timeout:
        # Yield only: writability is reported below whatever happens, so sleeping for the full timeout would
        # throttle every message to .05 s (a 300-message replay took 15 s).
        time.sleep(min(timeout, .001))
    return [], list(write_fds)


def norm_path_key(path: Path | str) -> str:
    """Canonical path string for equality and dict keys (case-normalized on Windows)."""
    resolved = str(Path(path).resolve())
    return os.path.normcase(resolved) if IS_WINDOWS else resolved


def same_path(a: Path | str, b: Path | str) -> bool:
    return norm_path_key(a) == norm_path_key(b)


def is_root_dir(path: Path) -> bool:
    """True for filesystem roots: '/' on POSIX, 'C:\\' or UNC share roots on Windows."""
    resolved = path.resolve()
    return resolved.parent == resolved


def default_workdir() -> str:
    return os.getcwd() if IS_WINDOWS else "/app"


def session_lock_path(session_dir: Path, home_dir: Path | None = None) -> Path:
    """Where a session's advisory lock lives. On Windows it sits outside *session_dir* so trashing the folder can
    hold the lock across shutil.move without WinError 32."""
    if not IS_WINDOWS:
        return session_dir / ".state" / "session.lock"
    root = home_dir or Path(os.environ.get("FREEHAND_HOME") or (Path.home() / ".freehand"))
    key = hashlib.sha256(norm_path_key(session_dir).encode("utf-8")).hexdigest()[:20]
    return root / "locks" / f"session-{key}.lock"


# ---- file locking ------------------------------------------------------------------------------------------------- #
def _lock_handle(fd: int, *, exclusive: bool, blocking: bool) -> None:
    if IS_WINDOWS:
        handle = msvcrt.get_osfhandle(fd)
        flags = (_LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0) | (0 if blocking else _LOCKFILE_FAIL_IMMEDIATELY)
        ov = _OVERLAPPED()
        if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(ov)):
            err = ctypes.get_last_error()
            if not blocking and err in (_ERROR_LOCK_VIOLATION, _ERROR_IO_PENDING):
                raise BlockingIOError(err, "lock is held by another process")
            raise ctypes.WinError(err)
        return
    if fcntl is not None:
        flags = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB)
        fcntl.flock(fd, flags)


def _unlock_handle(fd: int) -> None:
    if IS_WINDOWS:
        handle = msvcrt.get_osfhandle(fd)
        ov = _OVERLAPPED()
        _kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(ov))
        return
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def file_lock(path: Path, *, exclusive: bool = True, blocking: bool = True, dir_mode: int = 0o700) -> Iterator[None]:
    """Cross-process advisory file lock (flock on POSIX, LockFileEx on Windows). Raises BlockingIOError when
    *blocking* is False and the lock is held."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=dir_mode)
    with open(path, "a+") as f:
        _lock_handle(f.fileno(), exclusive=exclusive, blocking=blocking)
        try:
            yield
        finally:
            try:
                _unlock_handle(f.fileno())
            except OSError:
                pass


def is_file_locked(path: Path) -> bool:
    """True when another handle currently holds an exclusive lock on *path*."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            _lock_handle(fd, exclusive=False, blocking=False)
        except BlockingIOError:
            return True
        except OSError:
            return False
        try:
            _unlock_handle(fd)
        except OSError:
            pass
        return False
    finally:
        os.close(fd)


# ---- atomic file replacement -------------------------------------------------------------------------------------- #
def replace_file(src: Path, dst: Path) -> None:
    """Atomically replace *dst* with *src*, retrying briefly on Windows sharing violations."""
    if not IS_WINDOWS:
        os.replace(src, dst)
        return
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == 19:
                raise
            time.sleep(0.01 * (attempt + 1))


def atomic_write_bytes(path: Path, data: bytes, *, private: bool = False, fsync: bool = False) -> bytes:
    """Write *data* to *path* through a unique sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700 if private else 0o777)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        if private:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                if fsync:
                    os.fsync(f.fileno())
        else:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                if fsync:
                    os.fsync(f.fileno())
        replace_file(tmp, path)
        if private and not IS_WINDOWS:
            os.chmod(path, 0o600)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return data


def atomic_write_text(path: Path, text: str, *, private: bool = False, fsync: bool = False) -> bytes:
    return atomic_write_bytes(path, text.encode("utf-8"), private=private, fsync=fsync)


# ---- process groups & trees --------------------------------------------------------------------------------------- #
def hidden_run_kwargs() -> dict[str, Any]:
    """subprocess kwargs for a console program the windowed app starts: no console window flashes.

    A GUI process holds no console, so Windows allocates one for every console child that does not ask it not to:
    a black window titled after the program appears for as long as `git rev-parse` takes. CREATE_NO_WINDOW is
    what suppresses that allocation; the child's pipes, cwd and exit code are unaffected.
    """
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}


def popen_group_kwargs(*, hide_window: bool = True) -> dict[str, Any]:
    """Popen kwargs placing a child in its own process group so Ctrl-C and tree termination are isolated."""
    if not IS_WINDOWS:
        return {"start_new_session": True}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP
    if hide_window:
        flags |= subprocess.CREATE_NO_WINDOW
    return {"creationflags": flags}


def detached_popen_kwargs() -> dict[str, Any]:
    """Popen kwargs for a background daemon that outlives its parent without flashing a Windows console."""
    if not IS_WINDOWS:
        return {"start_new_session": True}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    return {"creationflags": flags}


def create_process_job() -> int | None:
    """Create a Win32 Job Object for grouping a command and its descendants without killing detached children on
    normal exit (TerminateJobObject is called explicitly only on timeout/cancel)."""
    if not IS_WINDOWS:
        return None
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_BREAKAWAY_OK
    if not _kernel32.SetInformationJobObject(
        job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
    ):
        _kernel32.CloseHandle(job)
        return None
    return int(job)


_assigned_jobs_lock = threading.Lock()
_assigned_jobs: set[int] = set()


def assign_process_job(job: int | None, proc: subprocess.Popen[Any]) -> bool:
    if not IS_WINDOWS or not job:
        return False
    handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, proc.pid)
    if not handle:
        return False
    try:
        ok = bool(_kernel32.AssignProcessToJobObject(job, handle))
        if ok:
            with _assigned_jobs_lock:
                _assigned_jobs.add(int(job))
        return ok
    finally:
        _kernel32.CloseHandle(handle)


def close_process_job(job: int | None) -> None:
    if IS_WINDOWS and job:
        with _assigned_jobs_lock:
            _assigned_jobs.discard(int(job))
        _kernel32.CloseHandle(job)


def kill_process_tree(
    proc: subprocess.Popen[Any] | None,
    job: int | None = None,
    *,
    graceful: bool = False,
    pid: int | None = None,
) -> None:
    """Terminate *proc* and every descendant process (process group on POSIX, Job Object / taskkill on Windows)."""
    if not IS_WINDOWS:
        if proc is None:
            return
        sig = signal.SIGTERM if graceful else signal.SIGKILL
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate() if graceful else proc.kill()
            except OSError:
                pass
        return
    target_pid = proc.pid if proc is not None else pid
    # taskkill must run first, while the parent is still alive: it walks the live process table, and the shell's
    # children are not always in the Job Object. Git-bash (MSYS2) requests breakaway when it forks, so
    # TerminateJobObject kills bash and leaves the command running - measured here: a python child of bash survived
    # TerminateJobObject but died to taskkill /T given the same pid one line earlier.
    if target_pid:
        try:
            subprocess.run(
                ["taskkill", *(["/T"] if graceful else ["/F", "/T"]), "/PID", str(target_pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    if job:
        with _assigned_jobs_lock:
            assigned = int(job) in _assigned_jobs
        # Only trust TerminateJobObject when a process actually joined this job; an empty job succeeds as a no-op.
        if assigned:
            try:
                _kernel32.TerminateJobObject(job, 1)
            except OSError:
                pass
    if proc is not None:
        try:
            proc.kill()
        except OSError:
            pass


# ---- shells & executables ----------------------------------------------------------------------------------------- #
def resolve_executable(program: str) -> str:
    """Resolve *program* on PATH (needed on Windows where CreateProcess does not auto-append .cmd/.bat)."""
    if not IS_WINDOWS:
        return program
    return shutil.which(program) or program


def find_bash() -> str | None:
    """A real bash on Windows if one is installed: Git for Windows ships one, and the model writes bash."""
    found = shutil.which("bash")
    if found:
        return found
    for parent in (shutil.which("git"),):
        if parent:
            candidate = Path(parent).resolve().parent.parent / "bin" / "bash.exe"
            if candidate.is_file():
                return str(candidate)
    for fixed in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"):
        if Path(fixed).is_file():
            return fixed
    return None


def _is_bash(shell: str) -> bool:
    return Path(shell).stem.lower() in ("bash", "sh")


def shell_is_powershell() -> bool:
    """True when commands run through PowerShell, which needs the `&` call operator for executables."""
    return IS_WINDOWS and not _is_bash(find_shell())


def find_shell() -> str:
    """The shell Freehand runs commands in: bash/sh on POSIX; bash if Windows has one (the tool *is* bash), else PowerShell."""
    if not IS_WINDOWS:
        return shutil.which("bash") or shutil.which("sh") or "bash"
    bash = find_bash()
    if bash:
        return bash
    for candidate in ("pwsh", "powershell.exe", "powershell"):
        found = shutil.which(candidate)
        if found:
            return found
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    return str(Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def shell_name() -> str:
    if not IS_WINDOWS:
        return Path(os.environ.get("SHELL") or "sh").name
    return Path(find_shell()).stem


_PS_PREFIX = (
    "[Console]::InputEncoding = [Console]::OutputEncoding = $OutputEncoding = "
    "[System.Text.UTF8Encoding]::new($false)\n"
    "$global:LASTEXITCODE = 0\n"
)
_PS_SUFFIX = "\n$_fh_ok = $?\nif (-not $_fh_ok) { exit $(if ($LASTEXITCODE) { $LASTEXITCODE } else { 1 }) }\n"


_WIN_CMDLINE_UTF16_LIMIT = 30000  # Margin below Win32 CreateProcessW's 32,767 UTF-16 code-unit limit.


def prepare_shell_command(cmd: str) -> tuple[list[str], Path | None]:
    """Return (argv, optional_temp_script) for executing *cmd* in the platform's shell."""
    shell = find_shell()
    if not IS_WINDOWS or _is_bash(shell):
        return [shell, "-lc", cmd], None
    script = _PS_PREFIX + cmd + _PS_SUFFIX
    argv = [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]
    # Measure the escaped command line in UTF-16 code units (quotes expand and astral chars take two units).
    cmdline_utf16_units = len(subprocess.list2cmdline(argv).encode("utf-16-le")) // 2
    if cmdline_utf16_units > _WIN_CMDLINE_UTF16_LIMIT:
        fd, name = tempfile.mkstemp(prefix="freehand-cmd-", suffix=".ps1")
        with os.fdopen(fd, "wb") as f:
            # Windows PowerShell 5.1 needs a UTF-8 BOM to decode .ps1 files as UTF-8 instead of legacy ANSI.
            f.write(script.encode("utf-8-sig"))
        file_argv = [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", name]
        return file_argv, Path(name)
    return argv, None


def path_including(env: dict[str, str], *dirs: Path) -> dict[str, str]:
    """A copy of *env* with *dirs* first on PATH: entries already there are kept once, in order, so a bare command
    name reaches the installation that launched us even when the login shell's PATH lacks it."""
    out = dict(env)
    key = next((k for k in out if k.upper() == "PATH"), "PATH")
    inherited = [p for p in out.get(key, "").split(os.pathsep) if p]
    first = []
    for d in dirs:
        if d.is_dir() and not any(same_path(d, p) for p in [*first, *inherited]):
            first.append(str(d))
    out[key] = os.pathsep.join(first + inherited)
    return out


def own_command() -> str:
    """How a command the model runs reaches this Freehand: `freehand` when that name on PATH is this installation,
    else this interpreter (a source checkout, or a PATH without the installation's directory). The desktop app's
    bundled CLI is the program itself, not a Python that takes `-m`."""
    found = shutil.which("freehand")
    exe_dir = Path(sys.executable).resolve().parent
    if found:
        found_dir = Path(found).resolve().parent
        # Commands run in `bash -lc`, a login shell: a venv that only this process's PATH knows (uv run) is not on
        # its PATH, so the bare name would be one the model cannot run.
        venv = os.environ.get("VIRTUAL_ENV")
        venv_bin = Path(venv) / ("Scripts" if IS_WINDOWS else "bin") if venv else None
        only_in_venv = venv_bin is not None and same_path(found_dir, venv_bin)
        if not only_in_venv and (same_path(found_dir, exe_dir) or (
                IS_WINDOWS and same_path(found_dir, exe_dir / "Scripts"))):
            return "freehand"
    quoted = quote_shell_arg(sys.executable)
    if getattr(sys, "frozen", False):
        return quoted
    # The "&" call operator is PowerShell syntax; Windows also runs Git's bash, where it means "background".
    return f"& {quoted} -m freehand" if shell_is_powershell() else f"{quoted} -m freehand"


def quote_shell_arg(value: str) -> str:
    if not IS_WINDOWS or _is_bash(find_shell()):
        return shlex.quote(value)
    return "'" + value.replace("'", "''") + "'"


def prepare_shell_env(env: dict[str, str]) -> dict[str, str]:
    """Ensure child processes emit UTF-8 on Windows without overriding explicit caller settings."""
    if not IS_WINDOWS:
        return env
    out = dict(env)
    upper = {k.upper() for k in out}
    if "PYTHONUTF8" not in upper:
        out["PYTHONUTF8"] = "1"
    if "PYTHONIOENCODING" not in upper:
        out["PYTHONIOENCODING"] = "utf-8"
    return out


def normalize_output(text: str) -> str:
    return text.replace("\r\n", "\n") if IS_WINDOWS else text
