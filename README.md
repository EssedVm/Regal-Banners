# 王旗（Regal Banners）

《王旗》是一款双人同步下令的桌面策略游戏。两位真人共用一台电脑，在同一回合开始局面上分别秘密下令，双方锁定后同时公开并由引擎结算。交旗或击倒对方国王各得 1 分。第 100 回合或累计第 64 次离场所在回合完整结算后，按比分判定胜负或平局。

0.3.0 提供离线双人对局、棋盘与离场区操作、控制台、谱面、历史、双向动画和 JSON 存档。支持可信的外部 Bot 插件，可使用 Python 安装或 Windows x64 便携 ZIP。规则引擎和调试命令可单独安装。

- [形式化规则 v1.2](docs/王旗-形式化规则.md)
- [第二阶段需求与完整控制台命令](docs/王旗-第二阶段-GUI需求文档.md)
- [维护与验收指南](docs/第二阶段维护与验收.md)
- [变更日志](CHANGELOG.md)

## Windows 便携版

将 `Regal-Banners-0.3.0-windows-x64.zip` 解压到可写目录，双击其中的 `Regal Banners.exe`。所需运行环境已随包提供，`config.toml`、`bot/`、`saves/` 与 `logs/` 解压后即可使用。关闭游戏后可整体移动该目录。升级和旧数据导入见包内说明。[用户使用说明](packaging/windows/用户使用说明.md)

## Python 安装与启动

需要 Python 3.12 或更新版本，以及对应平台的 PySide6 Essentials wheel。实际验证环境为 Windows 11 x64（构建 26200）、Python 3.12.14、PySide6 Essentials 6.12.0。GUI 依赖声明为 `PySide6-Essentials>=6.8,<7`，其中包含 Qt Widgets、Qt SVG 和 Qt Test。安装后，游戏及随包 SVG 均可离线使用。[PySide6 Essentials 的模块与许可](https://pypi.org/project/PySide6-Essentials/)

在仓库根目录用 PowerShell 运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[gui]"
.\.venv\Scripts\regal-banners-gui.exe
```

升级已有安装时使用 `.\.venv\Scripts\python.exe -m pip install --upgrade ".[gui]"`。也可以用同一虚拟环境执行 `python -m gui`。macOS 和 Linux 使用 `python3 -m venv .venv`，虚拟环境入口位于 `.venv/bin/`。

要在打开窗口前生成完整配置和数据目录，安装后运行 `.\.venv\Scripts\regal-banners-init.exe`。也可以为初始化和启动指定同一个绝对路径，例如在 PowerShell 中运行下列命令。首次启动同样会自动初始化，已有数据会保留。

```powershell
$gameData = Join-Path (Get-Location) 'Game Data'
.\.venv\Scripts\regal-banners-init.exe --data-dir $gameData
.\.venv\Scripts\regal-banners-gui.exe --data-dir $gameData
```

`[gui]` 安装会带上配置所需的依赖。只需要在没有 Qt 的环境中生成或校验配置时，可以安装 `.[app]` 并使用 `regal-banners-init`。

## 本地双人操作

1. 启动后进入标准开局，由白方操作。点己方棋子再点目标，或将棋子拖到目标。移动回合下达移动、易位或换位命令，动作回合下达攻击或拾旗命令。拾旗可再次点击己方棋子所在的有旗格。
2. 可部署的棋子在离场区显示倒计时 `0`。从离场区点击或拖到目标格。遇到可能升变的行动时选择棋种，点击选择窗外可取消。重复相同鼠标行动可删除草稿。命令标记表示意图，结算结果由引擎决定。
3. 输入 `order list` 检查当前草稿。输入 `commit` 锁定命令并交给黑方。黑方提交后同步结算，下一回合由白方开始。获准下令时，界面会自动加入当回合强制国王部署命令，计入本方限额。
4. 点击右侧 `Game Record` 查看已结算回合，输入 `inspect` 查看完整回合日志。输入 `view live` 返回对局。输入 `takeback` 并确认可撤销真实对局最新一个回合。

控制台按 Enter 执行。用上下方向键浏览当前可见的输入历史，用 `help` 查看命令列表，或用 `help order` 查看单项帮助。文件夹路径含空格时使用双引号。出现 `[y/N]` 时可输入 `yes` 确认，或按 Esc、空 Enter、输入 `no` 取消。

```text
order e2 e4
order list
commit
order e7 e5
commit
inspect 1
view first
view live
save game
```

## 配置、存档与故障排查

Windows 的默认数据目录位于系统的 Local AppData 目录下，与旧版 Qt 入口一致。系统查询失败时使用绝对的 `LOCALAPPDATA` 或用户目录下的 `AppData\Local`，再附加 `Regal Banners`。macOS 为 `~/Library/Application Support/Regal Banners`，Linux 为 `$XDG_DATA_HOME/Regal Banners`，未设置绝对 `XDG_DATA_HOME` 时使用 `~/.local/share/Regal Banners`。数据目录包含 `config.toml`、`saves/`、`bot/` 和 `logs/`。

默认存取档路径为 `saves`，默认 Bot 路径为 `bot`。相对路径从 `config.toml` 所在目录解析，绝对路径继续指向原位置。输入 `config get save.directory` 或 `config get load.directory` 可查看配置值。程序会验证没有 `config_version` 的旧文件并备份原件，再写入 `config_version = 1`。Windows 旧配置中能按配置文件位置确定目标的盘符相对路径，会保存为指向同一目标的绝对路径。备份使用 `config.toml.bak` 或 `.bak.N`，重试迁移时复用内容相同的已有备份。

| 操作 | 示例 |
| --- | --- |
| 保存整个真实对局 | `save game`，或 `save game browse` 后选择位置 |
| 保存当前所见局面 | `save position`，也可在历史观察时使用 |
| 从 JSON 恢复 | `load` 从默认目录选择，`load browse` 从主目录选择。验证后确认 |
| 从当前所见局面重开 | `new current`。保留棋子、旗帜、比分和相对计时，将待结算回合重编号为 1 或 2 |
| 调整动画和方向 | `config set animation.speed 2`、`config set animation.enabled false`、`config set board.orientation black` |
| 修改或恢复配置 | `config set save.directory "D:\Chess Games"`、`config reload`、`config reset all` |

存档只记录规则状态、已结算历史和公开事件。读取失败时当前对局保持原样。配置可用文本编辑器修改，执行 `config reload` 后生效，校验失败时继续使用原有效配置。`bot.directory` 的修改在下次启动并重新扫描后生效。

外部修改后请先执行 `config reload`，再使用 `config set` 或 `config reset`。Windows 提示配置正在使用时，先完成外部编辑并关闭写入文件的程序，再重载。若冲突信息给出了额外保留文件的路径，请核对该文件与当前配置，再决定采用哪个版本。已有版本的配置可以通过符号链接读取，设置、重置和自动迁移需要普通配置文件。启动发现配置损坏或版本不兼容时，控制台会指出文件和原因，并使用默认设置。修正原文件后可重载。运行中误删配置时，`config reload` 可恢复最近一次有效的配置文件。

- 桌面入口找不到 Qt 时，确认启动和安装用了同一虚拟环境，再执行该环境的 `python -m pip install ".[gui]"`。用 `python -m gui` 可查看启动错误。
- 棋盘无法下令时，确认当前为真人下令阶段。观察结束用 `view live` 恢复权限，动画期间可继续查询或浏览谱面。
- 读档报告版本或重放错误时，保留原 JSON。用 `python -m engine replay 文件名` 检查完整对局的第一个不一致回合。单局面可用 `python -m engine show 文件名` 检查。

## 外部 Bot

将可信的单文件 `.py` 放进 `bot/` 后重新启动。发现完成后，用控制台的 `bots` 列出可用 Bot，用 `player black <ID>` 选择并确认。默认双方由真人操作。加载和搜索诊断见 `logs/bots.log`。失败的一方可用 `repeat black` 重试，或用 `player black human` 切回真人。

插件在独立工作进程以当前用户权限运行。接口示例和兼容范围见 [Bot 接入与维护](docs/第二阶段维护与验收.md#接入-bot)。

## 开发入口

| 路径 | 职责 |
| --- | --- |
| [engine/](engine/) | 规则、不可变快照、验证、确定性结算、结构化事件、版本化存档及调试 CLI。仅用标准库。 |
| [game_session/](game_session/) | 实时局面、历史、每方草稿和锁定、玩家组合、Bot 注册和异步调度。依赖引擎。 |
| [game_app/](game_app/) | 数据目录、配置、初始化、外部 Bot 发现及进程通信。目录和配置功能可独立使用。 |
| [gui/](gui/) | Qt 入口、界面、控制台、动画、谱面和随包 SVG。界面使用应用层提供的配置，经会话和引擎公共接口操作对局。 |
| [packaging/windows/](packaging/windows/) | Windows 便携包构建、依赖锁定、用户说明及验收脚本。 |
| [tests/](tests/) | 引擎回归、应用初始化和配置、控制台和会话、时间轴以及 Qt Widgets 集成测试。 |

`gui/orders.py` 集中解释鼠标和文字下令，`gui/controller.py` 把命令交给 `Match.set_draft` 或 `Match.commit`。会话在接收草稿时固化命令容器，双方锁定后调用一次 `record_turn`，更新真实快照和公开历史。查询与存档使用完整快照，Qt 动画使用独立的 `BoardView` 绘制数据。读档在后台建立 `VerifiedReplay`，得到用户确认后由会话同时更新正式局面、历史和游标。

维护指南包含新增命令、修改配置、棋盘、动画、谱面、素材、Bot 和存档格式的具体入口。[维护与验收指南](docs/第二阶段维护与验收.md)

### 引擎 API 与旧档

```python
from engine import Action, Command, Side, get_observation, new_game, resolve_turn, validate_commands

state = new_game()
white = (Command(state.board["e2"].piece_id, Action.MOVE, "e4"),)
black = (Command(state.board["d7"].piece_id, Action.MOVE, "d5"),)
observation = get_observation(state, Side.WHITE)
assert validate_commands(observation.state, Side.WHITE, white).valid
result = resolve_turn(state, white, black)
assert result.state.turn == 2 and state.turn == 1
```

用 `get_legal_commands`／`get_piece_legal_commands` 查询候选，用 `validate_draft` 验证未完成草稿。完整提交仍使用 `validate_commands`，包括强制国王部署。命令成功、失败原因和事件见 `TurnResult.command_results` 与 `TurnResult.events`。结算标签是实际回合编号，终局快照保留最后完成的回合编号，`GameState.next_turn` 给出下一次待结算的编号。

当前写入格式为 JSON 版本 **2**、规则版本 **1.2**。规则标签为 `1.1` 的版本 1 局面在通过状态校验后可读。版本 1 完整对局须按 v1.2 重放，验证旧事件字段和最终状态，再补齐攻击事件的展示字段。受重复落点或旧占领语义影响的回放会明确报错。保存兼容旧档时写入新版，可用旧版引擎继续查看原文件。

### 独立 CLI、测试与发布

只使用规则引擎时，安装 `python -m pip install ".[test]"` 后执行下列步骤。原有 `regal-banners` 入口等效于 `python -m engine`。

```powershell
python -m engine new --save start.json
python -m engine legal white --state start.json --piece 13
python -m engine show start.json
python -m pytest -q tests/engine
```

将 `[{"piece_id": 13, "action": "MOVE", "target": "e4"}]` 保存为 `white.json`，然后验证回放。

```powershell
python -m engine turn start.json --white '@white.json' --black '[]' --save next.json --record game.json
python -m engine replay game.json
```

开发环境可使用以下命令。构建操作生成源码包与 wheel，建议从仓库之外验证安装后的入口、资源和存档。

```powershell
python -m pip install -e ".[gui,test]"
python -m pytest -q tests/game_app
python -m pytest -q tests/gui/test_controller.py tests/gui/test_animation.py
python -m pytest -q tests/gui/test_widgets.py
python -m pytest -q
python -m pip install build
python -m build
```

构建同一提交的 Python 包和 Windows 便携 ZIP 时，使用 Windows 11 x64、64 位 CPython 3.12.14 和 Git 执行 `python packaging/windows/build_release.py`。构建器使用锁定依赖，输出 ZIP、wheel、sdist、构建记录和 SHA-256 校验文件。依赖已下载时可用 `--wheelhouse` 离线构建。[构建与验收说明](docs/第二阶段维护与验收.md#构建-windows-便携包)

随包 SVG 为项目原创，替换方式和署名位置见 [素材说明](gui/assets/LICENSES.md)。正式 Bot 算法留待后续。
