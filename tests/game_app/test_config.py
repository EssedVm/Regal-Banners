import tomllib
from pathlib import Path

import pytest

from game_app.config import CONFIG_VERSION, Config, ConfigError, default_config_toml


def test_initialization_writes_complete_comment_template(tmp_path):
    config = Config(tmp_path / "config.toml")
    config.initialize()
    template = default_config_toml()
    assert config.file.read_bytes().decode("utf-8") == template
    fields = tomllib.loads(template)
    assert fields.pop("config_version") == CONFIG_VERSION
    assert {f"{section}.{key}": value for section, values in fields.items()
            for key, value in values.items()} == config.defaults()
    assert template.count("#") >= len(config.schema)
    assert config.directory("save") == config.directory("load") == tmp_path / "saves"
    assert config.directory("bot") == tmp_path / "bot"


def test_paths_follow_toml_location_and_keep_absolute_paths(tmp_path, monkeypatch):
    config = Config(tmp_path / "other data" / "config.toml")
    config.initialize()
    external = tmp_path / "外部 Bot"
    config.set("save.directory", "my games")
    config.set("load.directory", "archive")
    config.set("bot.directory", str(external))
    monkeypatch.chdir(tmp_path)
    assert config.directory("save") == config.file.parent / "my games"
    assert config.directory("load") == config.file.parent / "archive"
    assert config.directory("bot") == external


def test_set_and_reset_preserve_comments_and_unmodified_text(tmp_path):
    config = Config(tmp_path / "config.toml")
    original = (b"# player notes\r\nconfig_version = 1\r\n\r\n"
                b"[animation]  # playback\r\nspeed  =  2.0  # faster\r\n"
                b"[board]\r\norientation = 'black' # from the top\r\n")
    config.file.write_bytes(original)
    config.initialize()
    assert config.file.read_bytes() == original and config.get("board.orientation") == "black"

    config.set("animation.speed", "3")
    assert config.file.read_bytes() == original.replace(b"2.0", b"3.0")
    config.reset("animation.speed")
    assert config.file.read_bytes() == original.replace(b"2.0", b"1.0")

    config.reset("all")
    updated = config.file.read_bytes()
    assert all(comment in updated for comment in (b"# player notes", b"# playback", b"# faster", b"# from the top"))
    assert b"\n" not in updated.replace(b"\r\n", b"")
    assert config.get("board.orientation") == "white"
    assert config.get("bot.directory") == "bot"


@pytest.mark.parametrize(("invalid", "message"), [
    (b"config_version = 1\n[board\n", "Unexpected"),
    (b"config_version = 1\n[board]\ncoordinates = 1\n", "coordinates must"),
    (b"config_version = 1\n[board]\nunknown = true\n", "Unknown configuration key"),
    (b"config_version = 1\n[unknown]\nkey = true\n", "Unknown configuration section"),
    (b"config_version = 2\n", "Unsupported config_version"),
    (b"config_version = true\n", "Unsupported config_version"),
    (b"\xff", "utf-8"),
])
def test_reload_failure_preserves_last_valid_values_and_disk(tmp_path, invalid, message):
    config = Config(tmp_path / "config.toml")
    config.initialize()
    config.file.write_bytes(b'config_version = 1\n[board]\norientation = "black"\n')
    config.reload()
    config.file.write_bytes(invalid)

    with pytest.raises(ConfigError, match=message) as caught:
        config.reload()
    assert str(config.file) in str(caught.value)
    with pytest.raises(ConfigError, match="config reload"):
        config.reset("all")
    assert config.get("board.orientation") == "black"
    assert config.file.read_bytes() == invalid
    assert not list(tmp_path.glob("*.bak*"))


def test_does_not_overwrite_external_edits_until_reload(tmp_path, monkeypatch):
    config = Config(tmp_path / "config.toml")
    config.initialize()
    edit = b'config_version = 1\n[board]\norientation = "black" # edited\n'
    config.file.write_bytes(edit)
    with pytest.raises(ConfigError, match="changed on disk"):
        config.set("animation.speed", "2")
    assert config.file.read_bytes() == edit
    assert config.get("board.orientation") == "white"
    config.reload()
    config.set("animation.speed", "2")
    assert b"# edited" in config.file.read_bytes() and config.get("board.orientation") == "black"

    check = config._check_disk

    def edit_before_replacement(expected):
        config.file.write_bytes(edit)
        check(expected)

    monkeypatch.setattr(config, "_check_disk", edit_before_replacement)
    with pytest.raises(ConfigError, match="changed on disk"):
        config.reset("animation.speed")
    assert config.file.read_bytes() == edit and config.get("animation.speed") == 2
    assert tuple(tmp_path.iterdir()) == (config.file,)


def test_missing_file_recovers_last_document_on_reload_and_edit(tmp_path):
    config = Config(tmp_path / "config.toml")
    original = b'config_version = 1\n[board]\norientation = "black" # remember this\n'
    config.file.write_bytes(original)
    config.initialize()
    config.file.unlink()
    config.reload()
    assert config.file.read_bytes() == original and config.get("board.orientation") == "black"
    config.file.unlink()
    config.set("animation.speed", "2")
    assert b"# remember this" in config.file.read_bytes()
    assert config.get("board.orientation") == "black" and config.get("animation.speed") == 2


def test_failed_console_write_preserves_disk_and_runtime(tmp_path, monkeypatch):
    config = Config(tmp_path / "config.toml")
    config.initialize()
    original = config.file.read_bytes()

    def fail_replace(path, destination):
        raise PermissionError("replace denied")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(PermissionError, match="replace denied"):
        config.set("animation.speed", "2")

    assert config.get("animation.speed") == 1
    assert config.file.read_bytes() == original
    assert tuple(tmp_path.iterdir()) == (config.file,)


def test_legacy_migration_validates_and_preserves_original_backup(tmp_path):
    config = Config(tmp_path / "config.toml")
    legacy = b'# custom\r\n[board]\r\norientation = "black" # keep\r\n'
    config.file.write_bytes(legacy)
    older_backup = config.file.with_name("config.toml.bak")
    older_backup.write_bytes(b"an earlier backup")
    config.initialize()
    migrated = config.file.read_bytes()
    assert older_backup.read_bytes() == b"an earlier backup"
    assert config.file.with_name("config.toml.bak.1").read_bytes() == legacy
    assert b"# custom" in migrated and b"# keep" in migrated
    assert b"\n" not in migrated.replace(b"\r\n", b"")
    assert tomllib.loads(migrated.decode("utf-8"))["config_version"] == CONFIG_VERSION
    assert config.get("board.orientation") == "black" and config.get("bot.directory") == "bot"
    config.initialize()
    assert config.file.read_bytes() == migrated and len(list(tmp_path.glob("*.bak*"))) == 2


def test_invalid_legacy_neither_migrates_nor_creates_a_backup(tmp_path):
    config = Config(tmp_path / "config.toml")
    legacy = b"[animation]\nspeed = -1.0\n"
    config.file.write_bytes(legacy)
    with pytest.raises(ConfigError, match="animation.speed"):
        config.initialize()
    assert config.file.read_bytes() == legacy and config.get("animation.speed") == 1
    assert tuple(tmp_path.iterdir()) == (config.file,)


@pytest.mark.parametrize("failure", ["backup", "replace"])
def test_failed_migration_preserves_original_file_and_runtime(tmp_path, monkeypatch, failure):
    config = Config(tmp_path / "config.toml")
    config.set("board.orientation", "black")
    legacy = b'[board]\norientation = "white" # edited while running\n'
    config.file.write_bytes(legacy)
    backup = config.file.with_name("config.toml.bak")
    if failure == "backup":
        path_open = Path.open

        def fail_backup(path, mode="r", *args, **kwargs):
            if path == backup and mode == "xb":
                raise PermissionError("backup denied")
            return path_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", fail_backup)
    else:
        def fail_replace(path, destination):
            raise PermissionError("replace denied")

        monkeypatch.setattr(Path, "replace", fail_replace)

    with pytest.raises(PermissionError, match=failure):
        config.reload()
    assert config.get("board.orientation") == "black" and config.file.read_bytes() == legacy
    if failure == "replace":
        assert backup.read_bytes() == legacy
    else:
        assert not backup.exists()
