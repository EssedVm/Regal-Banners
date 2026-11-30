from pathlib import Path

from game_app.bot_protocol import BUNDLED_STDLIB
from game_app.paths import APP_NAME
from PyInstaller.utils.hooks import collect_data_files

analysis = Analysis(
    [str(Path(SPECPATH) / "portable_main.py")],
    datas=collect_data_files("gui", includes=["assets/*.svg", "assets/LICENSES.md"]),
    hiddenimports=list(BUNDLED_STDLIB),
    module_collection_mode={"PySide6": "py", "shiboken6": "py"},
)
archive = PYZ(analysis.pure)
launcher = EXE(archive, analysis.scripts, [], exclude_binaries=True, name=APP_NAME,
               icon=str(Path(SPECPATH) / "launcher.ico"), console=False, upx=False)
bundle = COLLECT(launcher, analysis.binaries, analysis.datas, name=APP_NAME, upx=False)
