"""English file error messages for hosts with localized system diagnostics."""

from errno import EACCES, EBUSY, EEXIST, EINVAL, EIO, EISDIR, ENAMETOOLONG, ENOENT, ENOSPC, ENOTDIR, EPERM, EROFS

FILE_ERRORS = {
    EACCES: "Access denied",
    EPERM: "Operation not permitted",
    ENOENT: "File or folder not found",
    EEXIST: "The file already exists",
    EBUSY: "The file is in use",
    EINVAL: "Invalid file name or operation",
    EIO: "File input/output error",
    EISDIR: "Expected a file, found a folder",
    ENAMETOOLONG: "The path is too long",
    ENOSPC: "No space left on the device",
    ENOTDIR: "Expected a folder, found a file",
    EROFS: "The file system is read-only",
}


def error_text(error: Exception) -> str:
    if not isinstance(error, OSError):
        return str(error)
    reason = FILE_ERRORS.get(error.errno, f"File system error (code {error.errno})")
    path = error.filename2 or error.filename
    return f'{reason}: "{path}".' if path else f"{reason}."
