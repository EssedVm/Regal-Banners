"""Check the notices required by the separately bundled Python runtime DLLs."""

from pathlib import PurePosixPath


def check_native_licenses(files: set[str]) -> None:
    notices = {"libffi-": "libffi.txt", "libssl-": "OpenSSL.txt", "libcrypto-": "OpenSSL.txt"}
    for name in sorted(files):
        binary = PurePosixPath(name).name.lower()
        if name.startswith("_internal/") and binary.endswith(".dll"):
            for prefix, notice in notices.items():
                if binary.startswith(prefix) and f"_internal/licenses/{notice}" not in files:
                    raise AssertionError(f"Missing license for {name}: {notice}")
