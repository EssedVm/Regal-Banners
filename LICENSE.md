# Regal Banners License

《王旗》项目贡献者以 **Creative Commons Attribution-ShareAlike 4.0 International（CC BY-SA 4.0）** 许可共享项目的源代码、文档及原创美术，包括棋子、旗帜和启动器图标。转发时请署名《王旗》（Regal Banners）项目贡献者，附上项目来源及许可链接，并注明所作修改。分发改作时须遵循相同方式共享条款。[项目来源](https://github.com/EssedVm/Regal-Banners) · [许可正文](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en)

## Windows 便携版第三方许可

随附的第三方组件各依其原许可分发。下表中的 `_internal/` 路径以 Windows 便携 ZIP 解压后的游戏目录为基准。

| 组件 | 许可和来源 |
| --- | --- |
| CPython 3.12.14 | PSF 许可与随附声明。原文见 `_internal/licenses/Python.txt`。[CPython 发行源码](https://www.python.org/downloads/release/python-31214/) |
| libffi 3.4.2（`libffi-8.dll`） | 版权与许可见 `_internal/licenses/libffi.txt`。[实际 Windows 构建使用的源码](https://github.com/python/cpython-source-deps/tree/16fad4855b3d8c03b5910e405ff3a04395b39a98) |
| OpenSSL 3.5.8（`libcrypto-3-x64.dll`、`libssl-3-x64.dll`） | Apache License 2.0。原文见 `_internal/licenses/OpenSSL.txt`。[OpenSSL 源码](https://github.com/openssl/openssl/tree/openssl-3.5.8) |
| Qt、PySide6 Essentials、Shiboken 6.12.0 | 此包使用开源版，按 LGPL v3 条款分发 Qt 和 Qt for Python 库。GPL v3 与 LGPL v3 原文及上游轮包声明随包附带。动态库和 Python 绑定位于 `_internal/PySide6/` 与 `_internal/shiboken6/`，可替换为兼容的重编译版本。可为调试这些改动进行反向工程。[Qt 6.12.0 源码](https://download.qt.io/archive/qt/6.12/6.12.0/single/) · [Qt for Python 6.12.0 源码](https://github.com/pyside/pyside-setup/tree/v6.12.0) · [Qt 第三方组件](https://doc.qt.io/qt-6/licenses-used-in-qt.html) |
| TOML Kit 0.15.3 | MIT 许可。原文见 `_internal/licenses/TOML-Kit.txt`。[TOML Kit 源码](https://github.com/python-poetry/tomlkit/tree/0.15.3) |
| PyInstaller 6.22.3 启动器 | GPL v2 或更新版本，附应用分发例外。见 `_internal/licenses/PyInstaller.txt`。[PyInstaller 源码](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3) |
| Microsoft Visual C++ Runtime | `_internal` 内随 Python 或 Qt 库携带的运行库归 Microsoft 所有。[Microsoft Visual C++ Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) |

第三方组件的许可原文在 `_internal/licenses/`。
