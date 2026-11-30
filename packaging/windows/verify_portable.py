"""Run the Windows release acceptance checks against an extracted ZIP."""

import argparse
import ctypes
import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from zipfile import ZipFile

from _licenses import check_native_licenses


APP = "Regal Banners"
CALLBACK = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p) if os.name == "nt" else None
USER32 = ctypes.WinDLL("user32", use_last_error=True) if os.name == "nt" else None


def eventually(condition, description, timeout=10):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := condition():
            return result
        sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}")


def windows(process: subprocess.Popen, title: str):
    matches = []

    @CALLBACK
    def visit(handle, unused):
        owner = ctypes.c_ulong()
        USER32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        text = ctypes.create_unicode_buffer(256)
        USER32.GetWindowTextW(handle, text, len(text))
        if owner.value == process.pid and text.value == title and USER32.IsWindowVisible(handle):
            matches.append(handle)
        return 1

    USER32.EnumWindows(visit, None)
    return matches[0] if matches else None


def post(handle, message, argument=0, extra=0):
    if not USER32.PostMessageW(handle, message, argument, extra):
        raise ctypes.WinError(ctypes.get_last_error())


def command(window, text):
    for char in text:
        post(window, 0x0102, ord(char), 1)  # WM_CHAR
    post(window, 0x0100, 13, 1)  # WM_KEYDOWN, VK_RETURN
    post(window, 0x0101, 13, 1)  # WM_KEYUP, VK_RETURN
    sleep(0.12)


def _load(process, window, path: Path):
    command(window, "load")
    dialog = eventually(lambda: windows(process, "Load a position or game"), "the native load dialog")
    edits = []

    @CALLBACK
    def edit(handle, unused):
        class_name = ctypes.create_unicode_buffer(64)
        USER32.GetClassNameW(handle, class_name, len(class_name))
        if class_name.value == "Edit" and USER32.IsWindowVisible(handle):
            edits.append(handle)
        return 1

    USER32.EnumChildWindows(dialog, edit, None)
    if not edits:
        raise AssertionError("Could not find the filename field in the native load dialog.")
    filename = ctypes.c_wchar_p(str(path))
    USER32.SendMessageW(edits[0], 0x000C, 0, ctypes.cast(filename, ctypes.c_void_p).value)  # WM_SETTEXT
    USER32.GetDlgItem.restype = ctypes.c_void_p
    post(USER32.GetDlgItem(dialog, 1), 0x00F5)  # BM_CLICK on the dialog's Open button
    eventually(lambda: not windows(process, "Load a position or game"), "load dialog closing")
    sleep(0.7)  # The application verifies the recording before asking for confirmation.
    command(window, "yes")


@contextmanager
def launch(root: Path, workdir: Path):
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"} and not key.startswith("QT_")}
    windows_dir = Path(env["SYSTEMROOT"])
    env["PATH"] = f"{windows_dir / 'System32'};{windows_dir}"
    process = subprocess.Popen([str(root / f"{APP}.exe")], cwd=workdir, env=env)
    window = None
    try:
        window = eventually(lambda: windows(process, APP), "the native frozen window", timeout=20)
        yield process, window
    finally:
        if process.poll() is None:
            if window is not None:
                command(window, "exit")
                command(window, "yes")
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()
                raise
        if window is not None and process.returncode != 0:
            raise AssertionError(f"The frozen application exited with status {process.returncode}.")


def configure(root: Path):
    config = root / "config.toml"
    text = config.read_text(encoding="utf-8")
    assert tomllib.loads(text)["bot"]["directory"] == "bot"
    config.write_text(text.replace("enabled = true", "enabled = false") + "\n# 手改设置\n", encoding="utf-8")


def latest_save(root: Path, window, *, newer_than=(), directory: Path | None = None):
    deadline = monotonic() + 4
    known = set(newer_than)
    destination = directory if directory is not None else root / "saves"
    while monotonic() < deadline:
        command(window, "save game")
        sleep(0.2)
        paths = [path for path in destination.glob("*.json") if path not in known and path.stat().st_size]
        if paths:
            path = max(paths, key=lambda path: path.stat().st_mtime_ns)
            return path, json.loads(path.read_text(encoding="utf-8"))
    raise AssertionError("No new save reached the configured path.")


def board_positions(game):
    return {piece["position"] for piece in game["final_state"]["pieces"] if piece["position"] is not None}


def extract(bundle: Path, directory: Path) -> Path:
    with ZipFile(bundle) as archive:
        files = set(archive.namelist())
        for name in ("bot/", "saves/", "logs/", f"{APP}.exe", "config.toml", "README.md",
                     "LICENSE.md", "CHANGELOG.md", "docs/ARCHITECTURE.md", "docs/BOT_API.md",
                     "docs/CONFIG.md", "docs/GUI.md", "docs/RULES.md", "docs/TESTING.md",
                     "_internal/licenses/Python.txt"):
            assert f"{APP}/{name}" in files, name
        check_native_licenses({name.removeprefix(f"{APP}/") for name in files if name.startswith(f"{APP}/")})
        assert len([name for name in files if name.startswith(f"{APP}/_internal/gui/assets/") and name.endswith(".svg")]) == 13
        assert archive.testzip() is None
        archive.extractall(directory)
    return directory / APP


def verify(bundle: Path, workspace: Path) -> None:
    workdir = workspace / "无 Python 工作目录"
    workdir.mkdir()
    root = extract(bundle, workspace / "第一次解压 中文")
    configure(root)
    config = root / "config.toml"
    fixture = Path(__file__).with_name("fixtures") / "portable_fixture.py"
    shutil.copyfile(fixture, root / "bot" / fixture.name)
    absolute_saves = workspace / "绝对档案 目录"
    log_file = root / "logs" / "bots.log"
    with launch(root, root) as (_, window):
        eventually(lambda: log_file.exists() and "Registered Bot portable_fixture" in log_file.read_text(encoding="utf-8"),
                   "plugin registration in the release log")
        command(window, "config set board.orientation black")
        assert tomllib.loads(config.read_text(encoding="utf-8"))["board"]["orientation"] == "black"
        assert "# 手改设置" in config.read_text(encoding="utf-8")
        command(window, "order e2 e4")
        command(window, "commit")
        command(window, "order e7 e5")
        command(window, "commit")
        local, game = latest_save(root, window)
        assert game["final_state"]["turn"] == 2 and {"e4", "e5"} <= board_positions(game)
        command(window, f'config set save.directory "{absolute_saves}"')
        eventually(lambda: tomllib.loads(config.read_text(encoding="utf-8"))["save"]["directory"] == str(absolute_saves),
                   "absolute save directory being written")
    print("Native window, configuration write, local human round and save passed.", flush=True)

    moved = workspace / "搬移后 游戏"
    root.rename(moved)
    root = moved
    log_file = root / "logs" / "bots.log"
    before = log_file.read_bytes()
    with launch(root, workdir) as (_, window):
        eventually(lambda: len(log_file.read_bytes()) > len(before), "Bot registration after moving the directory")
        _, saved = latest_save(root, window, directory=absolute_saves)
        assert saved["final_state"]["turn"] == 1
        command(window, "config reset save.directory")
        eventually(lambda: tomllib.loads((root / "config.toml").read_text(encoding="utf-8"))["save"]["directory"] == "saves",
                   "relative save directory being restored")
        command(window, "player black portable_fixture")
        command(window, "yes")
        command(window, "depth black 2")
        command(window, "repeat black")
        command(window, "order e2 e4")
        command(window, "commit")
        eventually(lambda: "timed out" in log_file.read_text(encoding="utf-8"), "the frozen worker's hard timeout")
        stalled, game = latest_save(root, window, newer_than=(root / "saves" / local.name,))
        assert game["final_state"]["turn"] == 1
        command(window, "depth black 1")
        command(window, "repeat black")
        saves = [root / "saves" / local.name, stalled]

        def recovered():
            path, saved = latest_save(root, window, newer_than=saves)
            saves.append(path)
            sleep(0.25)
            return saved if saved["final_state"]["turn"] == 2 else None

        game = eventually(recovered, "the retried Bot round")
        assert game["final_state"]["turn"] == 2 and {"e4", "e5"} <= board_positions(game)
    print("Moved directory, frozen plugin imports and search, timeout and retry passed.", flush=True)

    updated = extract(bundle, workspace / "升级到 新目录")
    shutil.copyfile(root / "config.toml", updated / "config.toml")
    for name in ("saves", "logs", "bot"):
        shutil.copytree(root / name, updated / name, dirs_exist_ok=True)
    config = updated / "config.toml"
    legacy = config.read_bytes().replace(b"config_version = 1\n", b"").replace(b"config_version = 1\r\n", b"")
    assert "config_version" not in tomllib.loads(legacy.decode("utf-8"))
    config.write_bytes(legacy)
    config.chmod(stat.S_IREAD)
    try:
        with launch(updated, workdir):
            assert config.read_bytes() == legacy
            assert config.with_name("config.toml.bak").read_bytes() == legacy
    finally:
        config.chmod(stat.S_IREAD | stat.S_IWRITE)
    old_config = (root / "config.toml").read_bytes()
    with launch(updated, workdir) as (process, window):
        assert tomllib.loads(config.read_text(encoding="utf-8"))["config_version"] == 1
        assert len(list(updated.glob("config.toml.bak*"))) == 1
        copied = updated / "saves" / local.name
        _load(process, window, copied)
        _, game = latest_save(updated, window, newer_than=tuple((updated / "saves").glob("*.json")))
        assert game["final_state"]["turn"] == 2 and {"e4", "e5"} <= board_positions(game)
    assert (root / "config.toml").read_bytes() == old_config
    assert not any(workdir.iterdir())
    print("Separate-directory upgrade, failed migration preservation, backup reuse and native load passed.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("workspace", type=Path, help="a new writable directory for extracted test files")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("This verification requires a Windows desktop session.")
    USER32.SendMessageW.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
    USER32.GetDlgItem.argtypes = (ctypes.c_void_p, ctypes.c_int)
    workspace = args.workspace.resolve()
    workspace.mkdir()
    verify(args.zip.resolve(strict=True), workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
