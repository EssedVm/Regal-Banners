# 程序架构

《王旗》使用确定性规则引擎。真人和 Bot 都提交 `Command`，同一回合的两份完整提交基于同一开始快照。正式局面只在开局、读档、悔棋或结算时由会话更新，界面从会话读取并呈现。规则语义见 [形式化规则 v1.2](RULES.md)。

## 模块和依赖

```mermaid
flowchart LR
    Desktop["gui · Qt 桌面"] --> App["game_app · 初始化、配置、外部 Bot"]
    Desktop --> Session["game_session · 对局会话"]
    Desktop --> Engine["engine · 规则与存档"]
    App --> Session
    App --> Engine
    Session --> Engine
    Frozen["冻结启动入口"] --> Desktop
    Frozen --> App
```

箭头从调用方指向被依赖模块。`game_app.launch` 是冻结入口的分流适配器，按启动模式在函数内加载 GUI 或 Bot 工作进程。应用目录和配置初始化可用 `[app]` 在无 Qt 环境运行。`engine` 和 `game_session` 都仅依赖标准库及仓库内的下层模块。

| 模块 | 职责 |
| --- | --- |
| `engine/__init__.py`、`api.py`、`models.py` | 包级导出、公开的规则查询入口、不可变的局面与命令类型，以及 `TurnResult` 和结构化事件。 |
| `engine/commands.py`、`rules.py` | 结构合法性、单条候选、集合约束和预定落点，以及棋种属性、几何形状和规则常量。 |
| `engine/resolver.py`、`lifecycle.py`、`flags.py` | 同级快照、确定性结算、命令结果和事件。生命周期处理棋子离场、部署、升变、终局和从局面重开，旗帜模块维护旗帜状态与刷新。 |
| `engine/serialization.py`、`cli.py` | 版本化 JSON 局面、回放、类型校验及重放验证。调试 CLI 使用引擎接口独立运行。 |
| `game_session/match.py`、`bots.py` | `Match` 管理对局、历史、提交、玩家和 Bot 任务。`bots.py` 定义 Qt 无关的注册表和搜索类型。 |
| `game_app/paths.py`、`bootstrap.py`、`config.py`、`_config_files.py` | 选择数据根、初始化目录和配置、校验 TOML、迁移和安全发布配置文件。 |
| `game_app/bot_plugins.py`、`bot_protocol.py`、`bot_worker.py`、`launch.py` | 探测可信单文件插件，监督工作进程，验证本地消息，执行工厂或搜索。冻结入口分流 GUI 和工作进程。 |
| `gui/__main__.py`、`controller.py` | 桌面入口组装应用和窗口。控制器协调输入、呈现权限、确认、存取档和播放，推进会话轮询。 |
| `gui/console.py`、`orders.py`、`window.py`、`board.py` | 英文命令注册与解析，输入到 `Command` 的解释，以及 Qt 窗口、手势与绘制。 |
| `gui/animation.py`、`record.py`、`style.py`、`assets/` | 从正式快照和事件生成时间轴、谱面及日志，管理绘制样式与包内 SVG。 |
| `packaging/windows/`、`tests/` | 构建及验收两条发行渠道，按层覆盖规则、会话、应用、Qt 与发布脚本。 |

## 状态所有权

| 状态 | 所有者与读取途径 |
| --- | --- |
| 正式回合开始快照或终局快照 | 引擎的 `GameState` 是不可变值，棋子和旗帜映射是只读视图。引擎结算使用自己的临时工作数据并返回新快照。存档、查询和 Bot 分支模拟均可读取正式快照。 |
| 当前对局和公开历史 | 会话单一线程拥有 `Match`。当前快照 `Match.live` 取自 `Replay.final_state`。每项历史 `Turn` 保存回合开始快照及 `TurnResult`，`after` 取结果快照。`Match.shown` 由历史游标决定，实时模式与 `live` 相同。 |
| 草稿、锁定、玩家和搜索 | `Match` 按阵营持有命令元组、锁定状态、玩家、参数和任务。`set_draft()` 先固定为元组，再验证并替换。`draft()` 只给当前有权编辑的真人一方。搜索线程只接收 `SearchRequest`，结果由会话所属线程验证及采纳。 |
| 应用配置 | `AppPaths` 固定数据根。由初始化返回的 `Config` 持有当前有效值及用于冲突检测的最近有效文档，控制器按需读取。相对目录的基准由 `Config.directory()` 解释。 |
| 界面瞬时状态 | `Controller` 持有确认、文件选择与验证状态，以及动画过渡。`Window` 持有窗口、计时器、动画帧和输入控件。`Console` 保留分受众的内存历史，`Gestures` 保留选中与拖动。 |
| 动画绘制数据 | `Timeline` 从正式端点和结构化事件投影出 `BoardView`、`PieceView` 和帧。棋盘、离场区和信息栏可以绘制中间帧，规则、存档与搜索入口始终使用完整的 `GameState`。 |

`GameState.turn` 在进行中是待结算回合编号，终局时是最后结算完成的编号。`next_turn` 在终局用于计时和局面重开的编号参考。浏览历史只移动游标，并暂停自博弈。确认后的悔棋、换局和加载才替换真实对局。[历史与窗口行为](GUI.md)

## 主要调用链

| 场景 | 调用链与状态变化 |
| --- | --- |
| Python 启动 | `gui.__main__.main()` 解析数据目录并转交 Qt 参数，经 `AppPaths.select() → initialize_application()` 创建目录、加载配置，再构造 `QApplication`、`Match`、`Controller` 和 `Window`。无 Qt 初始化入口复用同一初始化函数。 |
| 插件发现 | GUI 后台执行 `discover_bots()`，为文件启动探测进程。`QTimer` 在 Qt 线程收取结果、登记到 `BotRegistry` 并显示失败摘要。玩家选择已注册 Bot 后才开始该方搜索。 |
| 下令 | `Gestures._target()` 或 `Console.order()` 经控制器和 `gui/orders.py` 解释动作。最终写入走 `Controller.edit() → Match.set_draft() → validate_draft()`。真人取得下令权时，`Controller.grant_editor()` 通过同一入口添加强制国王部署。 |
| 锁定与正式结算 | `Controller.commit() → Match.commit() → validate_commands()` 锁定真人提交。`Window.refresh()` 和命令提交均驱动 `Controller.tick()`。双方准备就绪且可以推进时，经 `Match.settle() → record_turn() → resolve_turn()` 一次完成结算，然后更新回放和公开历史。 |
| Bot 搜索 | `Match._start()` 以 `get_observation()` 创建请求并提交线程池。外部 `Bot.search` 适配器再启动工作进程，直接注册项在宿主线程内执行。`Match.poll()` 在所属线程检查任务、快照和完整命令集，通过才标记该方就绪。 |
| 历史、重开和悔棋 | `Controller.navigate() → Match.navigate()` 移动游标。`Controller.new()` 对选定快照可先调用 `restart_from_position()`，再经 `Match.new()` 安装回放。`Controller.takeback() → Match.takeback()` 取回真实末回合开始快照。 |
| 保存和读取 | `Controller.save()` 用 `save_state(Match.shown, path)` 或 `save_replay(Match.replay, path)` 落盘。`Controller.start_load()` 将 `load_verified_recording()` 交给后台线程。`_poll_load()` 收到结果后请求确认，确认通过才执行 `Match.replace()`。 |
| 动画和谱面 | `Controller` 选择过渡，`Window.refresh() → build_timeline() → Timeline.sample()` 投影绘制帧。动画完成时 `finish_animation()` 校验仍为当前过渡。谱面 `notation()` 和查询 `turn_log()` 消费同一正式 `Turn`。 |

规则验证分为候选或草稿、完整提交和结算时的效果判定。合法提交可能因同级冲突、路径、目标变化等产生失败结果。动画、谱面和日志使用引擎写入的事实，例如攻击事件的 `impact_square` 与 `target_occupant_id`、得分事件的 `amount`。扩展事件时在引擎进行判定的位置记录字段，再核对序列化及展示消费方。[输入与展示维护](GUI.md) · [Bot 接口](BOT_API.md)

<a id="recordings"></a>

## 存档、兼容性与维护

应用版本、规则版本、存档格式、配置格式与 Bot API 分别管理。0.3.0 写入 UTF-8 JSON，局面和回放信封的 `format` 为 `regal-banners/state` 和 `regal-banners/replay`，`version = 2`、`rules_version = "1.2"`。格式 2 使用 `flag_clock_offset` 和 `inherited_king_points` 保存重编号后的旗帜时间及继承的国王离场分。

- 格式 1 且规则标签为 `1.1` 的单局面经校验可读。旧回放须按 v1.2 重新执行，核对旧事件字段与最终状态，再用同一次重算补齐攻击事件的展示字段。同方重复落点或旧占领语义造成的差异可能使回放被拒绝。可保留原件，用原版引擎查看。将可用旧档再次保存会写为当前格式。
- `load_state()` 读取一张快照，`load_replay()` 读取回放。当前格式的读取和重放核验是两步，可用 `verify_replay()` 取得逐回合结果或用 `replay_game()` 取得核验后的最终快照。`load_recording()` 识别两类文件并返回 `Replay`。`load_verified_recording()` 一次完成识别和验证，返回 `VerifiedReplay`。单局面被包装为零回合回放。
- `VerifiedReplay` 校验内存记录类型及首尾局面的规则不变量，再核对逐回合事件及最终状态。`Match.replace()` 接收原始 `Replay` 并验证，或采用已经取得的 `VerifiedReplay`，随后同时安装回放、重建历史、复位游标，并清除旧草稿、锁定和搜索。校验失败或确认取消时保留原正式对局。
- 修改格式时维护 `FORMAT_VERSION`、`RULES_VERSION`、字段读取与验证，保留兼容旧档及预期拒绝的回归样本。保存用同目录临时文件在写完后替换目标。回放维护应同时核对 CLI 和 GUI 的校验路径。[序列化实现](../engine/serialization.py) · [回放回归](../tests/engine/test_desktop_api.py)

## 独立引擎入口

从 `engine` 导入查询、模型和 `resolve_turn()`。正式规则末尾的返回形式是算法示意。当前 Python 函数返回 `TurnResult`，使用 `state`、`events` 和 `command_results` 读取结果。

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

`python -m engine` 与已安装的 `regal-banners` 指令等效。使用 `--help` 或 `<subcommand> --help` 查看可用参数。子命令为 `new`（标准开局，可保存）、`show`（显示局面）、`legal`（单方候选）、`turn`（从局面提交两份命令、结算并可记录）和 `replay`（验证回放）。[可执行复现](TESTING.md#engine-cli)
