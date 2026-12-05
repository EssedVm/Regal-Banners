# 王旗（Regal Banners）

《王旗》是一款双人棋盘策略游戏。双方在同一局面秘密下令，提交后按优先级同步结算。游戏采用国际象棋的初始阵型，棋子的攻击、耐久、部署及旗帜计分遵循自己的规则。桌面客户端支持本地双人、历史观察、回合动画与可信 Python Bot 接入。独立规则引擎可用于模拟、开发 Bot 和校验回放。[形式化规则 v1.4](docs/RULES.md)

## 安装与启动

### Windows 便携版

在 Windows 11 x64 上，将 `Regal-Banners-0.4.0-windows-x64.zip` 完整解压到可写目录，双击 `Regal Banners/Regal Banners.exe`。随包提供 Python 和 Qt，可离线游玩。首次启动前即可编辑 `config.toml` 或把插件放入 `bot/`。搬移、升级和旧数据导入见 [便携版数据管理](#portable-data)。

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

从构建产物安装时，用实际 wheel 路径替换 `.`，需要的扩展写在路径后的方括号内，例如 `python -m pip install "regal_banners-0.4.0-py3-none-any.whl[gui]"`。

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

点击右侧谱面回看已结算回合，再点同一回合或输入 `view live` 返回实时。`save game` 保存完整对局，`load` 打开选档窗口。输入 `help` 查看全部命令，或用 `help order` 查看下令语法。退出时可点击窗口关闭按钮并选择 `Yes`，也可输入 `exit`，再用 `yes` 确认。[界面操作与命令](docs/GUI.md#console)

<a id="portable-data"></a>

## 便携版数据管理

| 文件或目录 | 用途 |
| --- | --- |
| `config.toml` | 编辑后在控制台运行 `config reload`。修改 `bot.directory` 后重启以扫描新目录。 |
| `saves/` | 默认存档目录。`save game` 保存完整对局，`save position` 保存当前局面，`load` 读取。 |
| `bot/` | 放入可信的单个 Python 插件文件后重启。输入 `bots` 查看，用 `player black <ID>` 选择。 |
| `logs/` | `bots.log` 记录插件加载与搜索诊断。搜索失败后可用 `repeat black` 重试黑方搜索。 |
| `docs/`、`README.md`、`CHANGELOG.md` | 规则、使用与开发文档，以及各版本变更。开发文档中的源码链接以仓库目录为基准。 |
| `LICENSE.md` | 项目许可与便携版第三方许可声明。 |
| `_internal/` | 运行库、程序资源与第三方许可原文。与同一版本的 EXE 一起移动。 |

退出游戏后可整体搬移目录。配置中的相对路径以 `config.toml` 所在目录为基准，绝对路径仍指向原位置。配置报错时，修正控制台指出的文件再重载。程序迁移旧格式的配置时会保留 `.bak` 备份。标准新局使用当前 `[rules]` 配置，读取存档时沿用该局规则。[配置与数据目录](docs/CONFIG.md)

### 升级、备份与导入

1. 退出游戏，备份旧目录或其中的 `config.toml`、`bot/`、`saves/` 和 `logs/`。
2. 将新版 ZIP 解压到新目录，复制旧数据，并用自己的配置替换新版默认模板。
3. 规则 1.4 读取 TOML 游戏存档，旧版 JSON 游戏存档请在原版本打开。外部 Bot 需适配 API 2。启动新版核对配置、Bot 和存档。若迁移失败，可从原目录启动旧版或从备份恢复。

从 Python 安装版导入时，可在资源管理器打开 `%LOCALAPPDATA%\Regal Banners`。如曾用 `--data-dir` 启动，则从指定目录取文件。若希望数据随便携目录搬移，可将配置中的绝对路径改为相对路径。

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
| [SAVE_FORMAT.md](docs/SAVE_FORMAT.md) | TOML 局面、命令、历史摘要与人工编辑示例。 |
| [GUI.md](docs/GUI.md) | 棋盘、控制台、历史、动画、谱面及界面维护。 |
| [CONFIG.md](docs/CONFIG.md) | 数据目录、全部配置及默认值、迁移和维护。 |
| [BOT_API.md](docs/BOT_API.md) | Bot 公开接口、插件示例、运行约定及接入维护。 |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | 模块依赖、状态所有权、调用链、引擎接口与存档兼容。 |
| [TESTING.md](docs/TESTING.md) | 自动化测试、桌面验收、复现示例与发行放行。 |
| [CHANGELOG.md](CHANGELOG.md) | 各版本重要变化。 |
| [LICENSE.md](LICENSE.md) | 项目采用 CC BY-SA 4.0，随附第三方组件依其原许可分发。 |
