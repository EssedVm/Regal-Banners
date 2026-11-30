"""Build the Python and Windows portable releases from the same Git commit."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from time import gmtime
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from _licenses import check_native_licenses


PYTHON = (3, 12, 14)
APP_NAME = "Regal Banners"


def _zip(directory: Path, destination: Path, timestamp: int) -> None:
    date = gmtime(timestamp)[:6]
    with ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in (directory, *sorted(directory.rglob("*"))):
            entry = path.relative_to(directory.parent).as_posix()
            if path.is_dir():
                info = ZipInfo(entry + "/", date)
                info.external_attr = (0o40755 << 16) | 0x10
                archive.writestr(info, b"")
            else:
                info = ZipInfo(entry, date)
                info.compress_type = ZIP_DEFLATED
                with path.open("rb") as source, archive.open(info, "w") as target:
                    shutil.copyfileobj(source, target)


def _common_environment(timestamp: int) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.update(SOURCE_DATE_EPOCH=str(timestamp), PYTHONUTF8="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


def build(source: Path, work: Path, output: Path, revision: str, timestamp: int, wheelhouse: Path | None) -> Path:
    """Assemble both distributions using a new environment and the selected source tree."""
    settings = source / "packaging" / "windows"
    env = _common_environment(timestamp)
    work.mkdir()
    staging = work / "release"
    staging.mkdir()
    venv = work / "env"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], cwd=work, env=env, check=True)
    python = venv / "Scripts" / "python.exe"

    def run(*arguments, cwd=work, capture=False):
        return subprocess.run([str(python), *map(str, arguments)], cwd=cwd, env=env, check=True,
                              capture_output=capture, text=True, encoding="utf-8")

    pip_sources = ["--no-index", "--find-links", str(wheelhouse)] if wheelhouse is not None else []
    run("-m", "pip", "install", "--require-hashes", "--only-binary=:all:", *pip_sources,
        "-r", settings / "requirements.lock.txt")
    run("-m", "build", "--no-isolation", "--sdist", "--outdir", staging, source)
    sdist, = staging.glob("*.tar.gz")
    with tarfile.open(sdist) as archive:
        archive.extractall(work / "sdist", filter="data")
    wheel_source, = (work / "sdist").iterdir()
    run("-m", "build", "--no-isolation", "--wheel", "--outdir", staging, wheel_source)
    wheel, = staging.glob("*.whl")
    run("-m", "pip", "install", "--no-index", "--no-deps", wheel)

    version = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    destination = output / f"{version}-{revision[:12]}"
    if destination.exists():
        raise FileExistsError(f"Release already exists at {destination}.")
    frozen = work / "frozen"
    run("-m", "PyInstaller", "--distpath", frozen, "--workpath", work / "pyinstaller",
        settings / "regal_banners.spec")
    bundle = frozen / APP_NAME
    run("-m", "game_app.bootstrap", "--data-dir", bundle)
    for name in ("README.md", "LICENSE.md", "CHANGELOG.md"):
        shutil.copyfile(source / name, bundle / name)
    shutil.copytree(source / "docs", bundle / "docs")
    licenses = bundle / "_internal" / "licenses"
    shutil.copytree(settings / "licenses", licenses)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    for package, name, filename in (
        ("tomlkit", "LICENSE", "TOML-Kit.txt"),
        ("PyInstaller", "COPYING.txt", "PyInstaller.txt"),
        ("PySide6-Essentials", "LicenseRef-Qt-Commercial.txt", "PySide6-upstream-notice.txt"),
        ("shiboken6", "LicenseRef-Qt-Commercial.txt", "Shiboken-upstream-notice.txt"),
    ):
        license_path = run("-c", "import sys; from importlib.metadata import distribution;"
                           "d=distribution(sys.argv[1]); print(next(d.locate_file(p) for p in d.files "
                           "if p.name == sys.argv[2] and 'licenses' in p.parts))",
                           package, name, capture=True).stdout.strip()
        shutil.copyfile(license_path, licenses / filename)

    check_native_licenses({path.relative_to(bundle).as_posix() for path in bundle.rglob("*") if path.is_file()})
    _zip(bundle, staging / f"Regal-Banners-{version}-windows-x64.zip", timestamp)
    metadata = {
        "revision": revision, "version": version, "python": sys.version,
        "windows": platform.version(), "architecture": platform.machine(),
        "source_date_epoch": timestamp,
        "build_packages": json.loads(run("-m", "pip", "list", "--format=json", capture=True).stdout),
    }
    (staging / "build.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    checksums = []
    for artifact in sorted(staging.iterdir()):
        with artifact.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        checksums.append(f"{checksum}  {artifact.name}")
    (staging / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", encoding="ascii", newline="\n")
    return staging.rename(destination)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="parent directory for release artifacts (default: dist)")
    parser.add_argument("--wheelhouse", type=Path, help="use already downloaded dependency wheels, offline")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64"):
        parser.error("The Windows package must be built on Windows x64.")
    if sys.implementation.name != "cpython" or sys.version_info[:3] != PYTHON or sys.maxsize <= 2**32:
        parser.error(f"Use 64-bit CPython {'.'.join(map(str, PYTHON))} for release builds.")
    root = Path(__file__).resolve().parents[2]
    output = (args.output if args.output is not None else root / "dist").resolve()
    output.mkdir(parents=True, exist_ok=True)
    wheelhouse = args.wheelhouse.resolve(strict=True) if args.wheelhouse is not None else None
    revision, timestamp = subprocess.check_output(
        ["git", "show", "-s", "--format=%H %ct", "HEAD"], cwd=root, text=True,
    ).split()
    with TemporaryDirectory(prefix="regal-build-", dir=output) as scratch:
        temporary = Path(scratch)
        archive = temporary / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", f"--output={archive}", revision], cwd=root, check=True)
        with ZipFile(archive) as source_zip:
            source = temporary / "source"
            source_zip.extractall(source)
        destination = build(source, temporary / "work", output, revision, int(timestamp), wheelhouse)
    message = f"Release artifacts: {destination}"
    try:
        print(message)
    except UnicodeEncodeError as error:
        print(message.encode(error.encoding, "backslashreplace").decode(error.encoding))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
