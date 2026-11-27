"""Filesystem operations for publishing configuration without losing a concurrent edit."""

import ctypes
import errno
import os
import sys
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path


@contextmanager
def configuration_lock(directory: Path):
    """Serialize configuration readers and writers across application processes."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        with _windows_lock(directory):
            yield
    else:
        import fcntl

        descriptor = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)


@contextmanager
def _windows_lock(directory: Path):
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create, wait, release, close = (
        kernel.CreateMutexW, kernel.WaitForSingleObject, kernel.ReleaseMutex, kernel.CloseHandle,
    )
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    release.argtypes = close.argtypes = (wintypes.HANDLE,)
    key = sha256(os.fsencode(os.path.normcase(directory.resolve()))).hexdigest()
    handle = create(None, False, f"Global\\RegalBannersConfig-{key}")
    if not handle:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(directory), code)
    try:
        result = wait(handle, 5000)
        if result == 258:  # WAIT_TIMEOUT
            raise TimeoutError(errno.ETIMEDOUT, "Configuration is busy", directory)
        if result not in (0, 128):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            code = ctypes.get_last_error()
            raise OSError(None, ctypes.FormatError(code), str(directory), code)
        try:
            yield
        finally:
            release(handle)
    finally:
        close(handle)


def publish_new(source: Path, destination: Path) -> None:
    """Publish a complete file while leaving an existing destination intact."""
    if os.name == "nt":
        source.rename(destination)
    else:
        os.link(source, destination)


def replace_retaining(source: Path, destination: Path) -> Path:
    """Exchange two names on platforms that support atomic exchange."""
    _exchange_unix(source, destination)
    return source


@contextmanager
def _windows_file(path: Path, access: int, share: int, *, flags: int = 0):
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create, close = kernel.CreateFileW, kernel.CloseHandle
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close.argtypes = (wintypes.HANDLE,)
    handle = create(str(path), access, share, None, 3, flags, None)  # OPEN_EXISTING
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(path), code)
    try:
        yield handle
    finally:
        close(handle)


def _copy_windows_access(current, staged, destination: Path) -> None:
    from ctypes import wintypes

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    read, write = security.GetKernelObjectSecurity, security.SetKernelObjectSecurity
    read.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                     ctypes.POINTER(wintypes.DWORD))
    write.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p)
    read.restype = write.restype = wintypes.BOOL
    dacl = 4  # DACL_SECURITY_INFORMATION
    size = wintypes.DWORD()
    read(current, dacl, None, 0, ctypes.byref(size))
    if not size.value:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(destination), code)
    descriptor = ctypes.create_string_buffer(size.value)
    if not read(current, dacl, descriptor, size, ctypes.byref(size)):
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(destination), code)
    if not write(staged, dacl, descriptor):
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(destination), code)


def replace_windows(source: Path, destination: Path, expected: bytes) -> bool:
    """Verify the destination with writers excluded, then publish in one rename."""
    import _winapi
    import msvcrt
    from ctypes import wintypes

    class RenameInfo(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
                    ("length", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]

    rename = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    rename.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    rename.restype = wintypes.BOOL
    filename = str(destination).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(ctypes.sizeof(RenameInfo) + len(filename))
    info = RenameInfo.from_buffer(buffer)
    info.flags = 3  # FILE_RENAME_REPLACE_IF_EXISTS | FILE_RENAME_POSIX_SEMANTICS
    info.length = len(filename)
    ctypes.memmove(ctypes.addressof(buffer) + RenameInfo.name.offset, filename, len(filename))

    # Deny write access, including handles that were already open. Share deletion
    # so the single-step rename can replace the open destination.
    with _windows_file(destination, 0x80000000, 5, flags=0x00200000) as current:
        if destination.is_symlink():
            return False
        # The CRT owns its handle. Duplicate it so the original guard remains active.
        process = _winapi.GetCurrentProcess()
        duplicate = _winapi.DuplicateHandle(process, current, process, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
        try:
            descriptor = msvcrt.open_osfhandle(duplicate, os.O_RDONLY | os.O_BINARY)
        except OSError:
            _winapi.CloseHandle(duplicate)
            raise
        with os.fdopen(descriptor, "rb") as stream:
            if stream.read(len(expected) + 1) != expected:
                return False
            with _windows_file(source, 0x50000, 7) as staged:  # DELETE | WRITE_DAC
                _copy_windows_access(current, staged, destination)
                if not os.path.samestat(os.fstat(stream.fileno()), destination.lstat()):
                    return False
                if not rename(staged, 22, buffer, len(buffer)):  # FileRenameInfoEx
                    code = ctypes.get_last_error()
                    raise OSError(None, ctypes.FormatError(code), str(destination), code)
    return True


def _exchange_unix(source: Path, destination: Path) -> None:
    library = ctypes.CDLL(None, use_errno=True)
    left, right = os.fsencode(source), os.fsencode(destination)
    if sys.platform.startswith("linux") and (exchange := getattr(library, "renameat2", None)) is not None:
        exchange.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        result = exchange(-100, left, -100, right, 2)  # AT_FDCWD, RENAME_EXCHANGE
    elif sys.platform == "darwin":
        exchange = library.renamex_np
        exchange.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        result = exchange(left, right, 2)  # RENAME_SWAP
    else:
        raise OSError(errno.ENOTSUP, "Safe configuration replacement is unavailable", destination)
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)
