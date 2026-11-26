import os
import subprocess
import sys
from pathlib import Path

import pytest

from game_app.bootstrap import initialize_application, main
from game_app.config import CONFIG_VERSION
from game_app.paths import APP_NAME, AppPaths


def test_default_and_explicit_python_roots_are_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("game_app.paths._windows_local_appdata", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    target = tmp_path / "custom data"
    assert AppPaths.select().root == tmp_path / "local" / APP_NAME
    assert AppPaths.select(target).root == target
    monkeypatch.chdir(tmp_path)
    assert AppPaths.select().root == tmp_path / "local" / APP_NAME
    assert AppPaths.select(target).root == target
    with pytest.raises(ValueError, match="absolute path"):
        AppPaths.select(Path("relative"))


def test_portable_root_is_the_executable_directory(tmp_path, monkeypatch):
    root = tmp_path / "便携 游戏"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(root / "Regal Banners.exe"))
    monkeypatch.chdir(tmp_path)
    paths = AppPaths.select()
    assert paths.root == root and paths.config_file == root / "config.toml"
    assert paths.bot_dir == root / "bot" and paths.saves_dir == root / "saves" and paths.logs_dir == root / "logs"
    with pytest.raises(ValueError, match="only available for Python"):
        AppPaths.select(tmp_path / "other")


def test_initializer_and_repeated_invocation_preserve_user_data(tmp_path):
    target = tmp_path / "数据 目录"
    source = Path(__file__).resolve().parents[2]
    env = os.environ | {"PYTHONPATH": str(source)}
    args = [sys.executable, "-B", "-m", "game_app.bootstrap", "--data-dir", str(target)]
    result = subprocess.run(args, cwd=tmp_path, env=env, check=True, capture_output=True, text=True)
    assert "Application data ready" in result.stdout
    paths = AppPaths(target)
    assert all(path.is_dir() for path in (paths.bot_dir, paths.saves_dir, paths.logs_dir))
    assert f"config_version = {CONFIG_VERSION}" in paths.config_file.read_text(encoding="utf-8")
    modified = b'config_version = 1\n[board]\norientation = "black" # by player\n'
    paths.config_file.write_bytes(modified)
    existing = paths.saves_dir / "existing.json"
    existing.write_text("saved", encoding="utf-8")
    subprocess.run(args, cwd=tmp_path, env=env, check=True, capture_output=True)
    assert paths.config_file.read_bytes() == modified and existing.read_text(encoding="utf-8") == "saved"


def test_failed_initialization_reports_file_and_keeps_it(tmp_path, capsys):
    paths = AppPaths(tmp_path)
    invalid = b"config_version = 42\n"
    paths.config_file.write_bytes(invalid)
    startup = initialize_application(paths)
    assert startup.issues and startup.config.get("board.orientation") == "white"
    assert main(["--data-dir", str(paths.root)]) == 1
    error = capsys.readouterr().err
    assert str(paths.config_file) in error and "Unsupported config_version 42" in error
    assert paths.config_file.read_bytes() == invalid


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Known Folder semantics")
def test_windows_default_matches_qt_even_when_environment_is_overridden(tmp_path):
    pytest.importorskip("PySide6.QtCore")
    script = """
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QStandardPaths
from game_app.paths import APP_NAME, AppPaths

app = QCoreApplication([])
app.setApplicationName(APP_NAME)
expected = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)).resolve()
assert AppPaths.select().root == expected, (AppPaths.select().root, expected)
"""
    result = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True,
                            env=os.environ | {"LOCALAPPDATA": str(tmp_path / "launcher override")})
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_initializer_reports_success_with_non_unicode_output(tmp_path):
    target = tmp_path / "中文 目录"
    args = [sys.executable, "-B", "-m", "game_app.bootstrap", "--data-dir", str(target)]
    result = subprocess.run(args, env=os.environ | {"PYTHONIOENCODING": "cp1252"}, capture_output=True)
    assert (target / "config.toml").is_file()
    assert result.returncode == 0, result.stderr.decode("cp1252")
    assert b"Application data ready" in result.stdout and b"Configuration:" in result.stdout
    assert str(target).encode("cp1252", "backslashreplace") in result.stdout
