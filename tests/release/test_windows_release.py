import importlib.util
import io
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest


WINDOWS = Path(__file__).resolve().parents[2] / "packaging" / "windows"


def script(name, monkeypatch):
    monkeypatch.syspath_prepend(str(WINDOWS))
    spec = importlib.util.spec_from_file_location(name, WINDOWS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("binary", ["libffi-8.dll", "libssl-3-x64.dll", "libcrypto-3-x64.dll"])
def test_portable_check_rejects_native_library_without_its_notice(tmp_path, monkeypatch, binary):
    verify = script("verify_portable", monkeypatch)
    bundle = tmp_path / "test.zip"
    with ZipFile(bundle, "w") as archive:
        for name in ("bot/", "saves/", "logs/", "Regal Banners.exe", "config.toml", "README.md", "LICENSE.md",
                     "CHANGELOG.md", "docs/ARCHITECTURE.md", "docs/BOT_API.md", "docs/CONFIG.md",
                     "docs/SAVE_FORMAT.md", "docs/GUI.md", "docs/RULES.md", "docs/TESTING.md", "_internal/licenses/Python.txt",
                     f"_internal/{binary}"):
            archive.writestr(f"Regal Banners/{name}", "placeholder")
        for index in range(13):
            archive.writestr(f"Regal Banners/_internal/gui/assets/{index}.svg", "placeholder")
    target = tmp_path / "extracted"
    with pytest.raises(AssertionError, match="license"):
        verify.extract(bundle, target)
    assert not target.exists()


@pytest.mark.skipif(sys.platform != "win32" or sys.version_info[:3] != (3, 12, 14), reason="Release Python")
def test_build_reports_published_directory_on_legacy_output_encoding(tmp_path, monkeypatch):
    release = script("build_release", monkeypatch)
    output = tmp_path / "中文路径"
    monkeypatch.setattr(sys, "argv", ["build_release.py", "--output", str(output)])
    monkeypatch.setattr(release.subprocess, "check_output", lambda *a, **kw: "aabbccdd889900 1750000000")

    def archive(command, **kwargs):
        with ZipFile(Path(command[3].removeprefix("--output=")), "w"):
            pass

    def build(source, work, output, revision, timestamp, wheelhouse):
        destination = output / "0.3.1-aabbccdd8899"
        destination.mkdir()
        (destination / "SHA256SUMS.txt").touch()
        return destination

    monkeypatch.setattr(release.subprocess, "run", archive)
    monkeypatch.setattr(release, "build", build)
    sink = io.BytesIO()
    with io.TextIOWrapper(sink, encoding="cp1252") as stdout:
        monkeypatch.setattr(sys, "stdout", stdout)
        assert release.main() == 0
        stdout.flush()
        assert b"Release artifacts:" in sink.getvalue()
    assert (output / "0.3.1-aabbccdd8899" / "SHA256SUMS.txt").is_file()
