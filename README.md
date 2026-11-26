# 王旗（Regal Banners）

《王旗》是一款双人同步下令的桌面策略游戏。两位真人共用一台电脑，在同一回合开始局面上分别秘密下令，双方锁定后同时公开并由引擎结算。交旗或击倒对方国王各得 1 分。第 100 回合或累计第 64 次离场所在回合完整结算后，按比分判定胜负或平局。

0.2.0 提供离线桌面游戏、棋盘和离场区操作、英文控制台、谱面、历史观察、悔棋、双向动画和 JSON 存档。第一阶段的独立引擎与调试命令仍可单独安装。第三阶段的 Bot 可通过现有注册和调度接口接入。

- [形式化规则 v1.2](docs/王旗-形式化规则.md)
- [第二阶段需求与完整控制台命令](docs/王旗-第二阶段-GUI需求文档.md)
- [维护与验收指南](docs/第二阶段维护与验收.md)
- [变更日志](CHANGELOG.md)

## 安装与启动

需要 Python 3.12 或更新版本，以及对应平台的 PySide6 Essentials wheel。实际验证环境为 Windows 11 x64（构建 26200）、Python 3.12.14、PySide6 Essentials 6.12.0。GUI 依赖声明为 `PySide6-Essentials>=6.8,<7`，其中包含 Qt Widgets、Qt SVG 和 Qt Test。安装后，游戏及随包 SVG 均可离线使用。[PySide6 Essentials 的模块与许可](https://pypi.org/project/PySide6-Essentials/)

在仓库根目录用 PowerShell 运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[gui]"
.\.venv\Scripts\regal-banners-gui.exe
```

升级已有安装时使用 `.\.venv\Scripts\python.exe -m pip install --upgrade ".[gui]"`。也可以用同一虚拟环境执行 `python -m gui`。macOS 和 Linux 使用 `python3 -m venv .venv`，虚拟环境入口位于 `.venv/bin/`。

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

Windows 默认配置文件为 `%LOCALAPPDATA%\Regal Banners\config.toml`，默认存档目录为同目录下的 `saves\`。其他系统使用 Qt 的 `AppLocalDataLocation`。输入 `config get save.directory` 或 `config get load.directory` 可查看目录设置。相对路径从 `config.toml` 所在目录解析。

| 操作 | 示例 |
| --- | --- |
| 保存整个真实对局 | `save game`，或 `save game browse` 后选择位置 |
| 保存当前所见局面 | `save position`，也可在历史观察时使用 |
| 从 JSON 恢复 | `load` 从默认目录选择，`load browse` 从主目录选择。验证后确认 |
| 从当前所见局面重开 | `new current`。保留棋子、旗帜、比分和相对计时，将待结算回合重编号为 1 或 2 |
| 调整动画和方向 | `config set animation.speed 2`、`config set animation.enabled false`、`config set board.orientation black` |
| 修改或恢复配置 | `config set save.directory "D:\Chess Games"`、`config reload`、`config reset all` |

存档只记录规则状态、已结算历史和公开事件。读取失败时当前对局保持原样。配置可用文本编辑器修改，执行 `config reload` 后生效，校验失败时继续使用原有效配置。

- 桌面入口找不到 Qt 时，确认启动和安装用了同一虚拟环境，再执行该环境的 `python -m pip install ".[gui]"`。用 `python -m gui` 可查看启动错误。
- 棋盘无法下令时，确认当前为真人下令阶段。观察结束用 `view live` 恢复权限，动画期间可继续查询或浏览谱面。
- 读档报告版本或重放错误时，保留原 JSON。用 `python -m engine replay 文件名` 检查完整对局的第一个不一致回合。单局面可用 `python -m engine show 文件名` 检查。

## 开发入口

| 路径 | 职责 |
| --- | --- |
| [engine/](engine/) | 规则、不可变快照、验证、确定性结算、结构化事件、版本化存档及调试 CLI。仅用标准库。 |
| [game_session/](game_session/) | 实时局面、历史、每方草稿和锁定、玩家组合、Bot 注册和异步调度。依赖引擎。 |
| [gui/](gui/) | Qt 入口、界面、控制台、动画、谱面、配置和随包 SVG。GUI 控制层通过会话和引擎公共接口操作。 |
| [tests/](tests/) | 引擎回归、控制台和会话、时间轴以及 Qt Widgets 集成测试。 |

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
python -m pytest -q tests/gui/test_controller.py tests/gui/test_animation.py
python -m pytest -q tests/gui/test_widgets.py
python -m pytest -q
python -m pip install build
python -m build
```

随包 SVG 为项目原创，替换方式和署名位置见[素材说明](gui/assets/LICENSES.md)。本阶段交付 Python 包和启动入口。正式 Bot 算法与独立 EXE 安装包留待后续。
