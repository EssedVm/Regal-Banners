# 王旗（Regal Banners）

《王旗》是一款双人棋盘策略游戏。双方在同一局面秘密下令，提交后按优先级同步结算。游戏采用国际象棋的初始阵型，棋子的攻击、耐久、部署及旗帜计分遵循自己的规则。桌面客户端支持本地双人、历史观察、回合动画与可信 Python Bot 接入。独立规则引擎可用于模拟、开发 Bot 和校验回放。[形式化规则 v1.3](docs/RULES.md)

## 安装与启动

### Windows 便携版

将 `Regal-Banners-0.3.0-windows-x64.zip` 完整解压到可写目录，双击 `Regal Banners/Regal Banners.exe`。随包提供运行环境，可离线游玩。首次启动前即可编辑 `config.toml` 或把插件放入 `bot/`。搬移、升级和旧数据导入见 [便携版使用说明](packaging/windows/用户使用说明.md)。

### Python 安装

需要 Python 3.12 或更新版本。桌面安装依赖对应平台和解释器的 PySide6 Essentials wheel。以下为在仓库根目录运行的 Windows PowerShell 示例。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[gui]"
.\.venv\Scripts\python.exe -m gui
```

在已激活的环境中也可用 `regal-banners-gui`。GUI 启动时使用系统用户数据目录，也可显式指定一个可写的绝对路径，例如 `python -m gui --data-dir "C:\Games\Regal Banners Data"`。路径、配置、存档和日志位置见 [配置](docs/CONFIG.md)。

| 用途 | 在仓库根目录安装 | 已安装环境的入口 |
| --- | --- | --- |
| 桌面客户端 | `python -m pip install ".[gui]"` | `python -m gui` 或 `regal-banners-gui` |
| 无 Qt 初始化 | `python -m pip install ".[app]"` | `python -m game_app.bootstrap` 或 `regal-banners-init` |
| 独立引擎 | `python -m pip install .` | `python -m engine --help` 或 `regal-banners --help` |

从构建产物安装时，用实际 wheel 路径替换 `.`，需要的扩展写在路径后的方括号内，例如 `python -m pip install "regal_banners-0.3.0-py3-none-any.whl[gui]"`。

## 快速开始

默认双方均为真人。白方点击或拖动本方棋子，再用 `commit` 锁定草稿。黑方接手输入，提交后结算整个回合。初次体验也可在窗口下方逐行输入以下命令。

```text
order e2 e4
order list
commit
order e7 e5
commit
inspect 1
```

这会把双方士兵移到 `e4`、`e5`，并查看首回合的公开日志。游戏的奇数回合用于移动，偶数回合用于攻击或拾旗。玩家通过交旗及使对方国王离场得分。

点击右侧谱面回看已结算回合，输入 `view live` 返回实时。`save game` 保存完整对局，`load` 打开选档窗口。输入 `help` 查看全部命令，或用 `help order` 查看下令语法。[界面操作与命令](docs/GUI.md#console)

<a id="build"></a>

## 测试、构建与发布

开发安装及测试流程见 [测试与验收](docs/TESTING.md)。构建 Python sdist 和 wheel 时，在虚拟环境中执行下面两条命令。默认输出至 `dist/`。

```powershell
python -m pip install build
python -m build
```

在 Windows 11 x64 上用 Git 和 64 位 CPython 3.12.14 从同一提交构建两条发行渠道。先提交拟发布的改动，再运行 `python packaging/windows/build_release.py`。它从 `HEAD` 构建 Windows 便携 ZIP、wheel、sdist、构建记录和 SHA-256 清单。依赖已准备时可传 `--wheelhouse` 离线构建。发布前验收安装包与原生便携窗口，发布时一起提供同批产物与校验文件。[发行验收](docs/TESTING.md#发行构建与放行)

## 文档

| 文档 | 内容 |
| --- | --- |
| [RULES.md](docs/RULES.md) | 正式游戏规则、状态不变量和规则回归案例。 |
| [GUI.md](docs/GUI.md) | 棋盘、控制台、历史、动画、谱面及界面维护。 |
| [CONFIG.md](docs/CONFIG.md) | 数据目录、全部配置及默认值、迁移和维护。 |
| [BOT_API.md](docs/BOT_API.md) | Bot 公开接口、插件示例、运行约定及接入维护。 |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | 模块依赖、状态所有权、调用链、引擎接口与存档兼容。 |
| [TESTING.md](docs/TESTING.md) | 自动化测试、桌面验收、复现示例与发行放行。 |
| [CHANGELOG.md](CHANGELOG.md) | 各版本重要变化。 |
