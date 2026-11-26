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
    """Replace a file and preserve the exact object displaced by the operation."""
    if os.name == "nt":
        return _replace_windows(source, destination)
    _exchange_unix(source, destination)
    return source


def _replace_windows(source: Path, destination: Path) -> Path:
    from ctypes import wintypes

    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                        wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p)
    replace.restype = wintypes.BOOL
    backup = source.with_name(source.name + ".previous")
    if replace(str(destination), str(source), str(backup), 0, None, None):
        return backup
    code = ctypes.get_last_error()
    if code == 1177:  # The original filename moved to the backup.
        try:
            publish_new(backup, destination)
        except OSError:
            raise OSError(errno.EIO, "Original configuration retained here", str(backup)) from None
    raise OSError(None, ctypes.FormatError(code), str(destination), code)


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
