# Bot 接口与开发规范

《王旗》支持可信的单文件 Python Bot 插件，以及在 Python 应用中直接注册 Bot。两种方式使用同一套搜索对象。启动时双方均为真人，仓库提供用于验收的测试替身。选人、设置搜索参数和自博弈命令见 [GUI](GUI.md#console)。

## 安装并试运行

将以下代码保存为 `fixture.py`，放入 `bot.directory` 指定的目录。重启 GUI，等启动扫描完成后执行 `bots`。再输入 `player black fixture` 和 `yes`，白方可以照常下令并提交。这个替身只提交本方必须执行的国王部署，其余回合交空命令集。[Bot 目录配置](CONFIG.md#settings)

```python
from engine import Command
from game_session import Bot, SearchRequest

BOT_API_VERSION = 2


def search(request: SearchRequest) -> tuple[Command, ...]:
    required = request.observation.required_deployment
    return (required,) if required is not None else ()


def create_bot() -> Bot:
    return Bot("fixture", "Test fixture", search)
```

两侧都选择该 Bot 后，输入 `step` 授权结算一个回合，等待谱面增加一项，再用 `inspect 1` 查看标准开局首回合的结果。切换玩家需要分别确认。需要立即以新的参数重开搜索时，使用 `repeat white` 或 `repeat black`。

## 从 API 1 升级

规则 1.4 移除了公开字段 `GameState.inherited_king_points`。新字段 `scored_flag_baseline` 是开始本局计分以前的已交付旗数；重开会清零双方比分。使用旧字段的插件须调整评估逻辑，核对通过后声明 `BOT_API_VERSION = 2`。宿主在探测阶段拒绝旧版插件。搜索函数、调度和 JSON 消息继续使用下列契约。

## 公开接入接口

### 插件入口与搜索对象

单文件插件提供一次形如 `BOT_API_VERSION = 2` 的顶层字面量赋值，以及可无参调用的 `create_bot()`。工厂返回 `Bot`。探测与每次搜索均会重新加载文件并调用工厂，应使 Bot 身份和能力声明稳定，避免依赖上一次搜索的模块全局状态。Python 安装版和 Windows 便携版都接受此入口。

| 接口 | 约定 |
| --- | --- |
| `Bot(bot_id, name, search, depth=None, time=None)` | `bot_id` 唯一，匹配 `[a-z][a-z0-9_-]*`。`human` 保留给真人。名称为非空白字符串，外部插件还必须通过 `str.isprintable()`。 |
| `search(request)` | 同步接收一个位置参数 `SearchRequest`，返回 `Sequence[Command]`，例如元组或列表。需要输出本方完整提交。 |
| `SearchParameter(default, minimum, maximum)` | 参数的默认值和闭区间，满足 `0 < minimum <= default <= maximum` 且上界有限。`depth` 的三个值均为整数，`time` 接受整数或有限数值，单位为秒。省略某项能力时，该项不可设置。 |
| `SearchRequest.observation` | `Observation(state, side, command_limit, required_deployment)`。提供回合开始的完整公开快照、本方、命令限额和强制国王部署命令或 `None`。 |
| `SearchRequest.depth`、`SearchRequest.seconds` | 当前搜索取得的深度和时间参数。未声明的参数为 `None`。控制台的 `time` 对应请求的 `seconds`。 |
| `SearchRequest.cancelled` | 提供 `is_set()`。搜索应在耗时循环或迭代之间检查，收到取消后尽快返回。 |

从 `game_session` 导入这些类型。直接接入的 Python 调用方可构造 `BotRegistry()`、调用 `register(bot)`，再传给 `gui.__main__.main(registry)`，或交给无 Qt 的 `Match(registry)`。已有直接注册项优先于外部文件的同名 ID。直接注册的搜索在宿主线程池中运行，依靠 `cancelled` 协作退出，外部工作进程的超时与终止机制仅适用于单文件插件。[Bot 类型与注册表](../game_session/bots.py) · [Python GUI 入口](../gui/__main__.py)

### 用引擎查询和模拟

从 `engine` 导入公开模型和函数。按只读快照使用 `Observation.state`，可用 `state.board["e2"]` 查棋格、用 `state.pieces[piece_id]` 查永久 ID。应用只向 Bot 提供这一侧的公开观察和搜索参数，双方待结算的草稿由会话持有。[引擎公开导出](../engine/__init__.py) · [模型定义](../engine/models.py)

| 任务 | 接口及语义 |
| --- | --- |
| 取得候选 | `get_legal_commands(state, side)` 和 `get_piece_legal_commands(state, piece_id)` 查询单条结构合法的候选。对路径、目标或拾旗的尝试可能在结算时失败。用 `get_command_placements(state, command)` 查合法移动类或部署命令的预定落点，也涵盖易位和士兵换位的第二枚棋子。 |
| 取得约束 | `get_observation(state, side)` 创建观察。`state.rules` 提供本局的复活时间、命令上限与国王离场惩罚、旗帜刷新时机及终局上限。`get_command_limit` 与 `get_required_deployment` 可分别读取该观察的两项约束。`get_piece_stats(piece_type)` 给出棋种的基础耐久、伤害和优先级。 |
| 组合提交 | `validate_draft(state, side, commands)` 可在组装中间步骤暂时缺少强制部署。`validate_commands(state, side, commands)` 检查完整集合，包括限额、重复参与、本方重复落点和强制部署。查看返回值的 `valid` 和 `issues`。 |
| 模拟双方回合 | `resolve_turn(state, white_commands, black_commands)` 按固定的白、黑参数顺序接收两份完整提交。模拟时由 Bot 自选对手假设。校验失败抛出 `InvalidCommandsError`，成功返回 `TurnResult(state, events, command_results)`。原快照可继续用于其他分支。`get_game_result(state)` 可查询结局。 |

`Command(piece_id, action, target=None, promotion=None)` 使用 `Action`、小写棋格及可选的 `PieceType`。移动回合可提交 `MOVE`、`CASTLE` 和 `PAWN_SWAP`；动作回合可提交 `ATTACK` 和 `PICK_FLAG`；符合条件时两类回合均可 `DEPLOY`。易位目标是国王的落点，士兵换位目标是未携旗士兵的起始格，拾旗使用行动者原格并省略 `target`。可能升变时可指定 `Q`、`R`、`B`、`N` 对应的 `PieceType`，省略时实际升变使用 `DEFAULT_PROMOTION`（皇后）。集合同一方的候选后务必执行完整校验。合法的空提交可直接返回 `()`。[正式规则](RULES.md) · [命令校验实现](../engine/commands.py)

### Windows 便携版的导入范围

便携发行明确收录并在冻结环境验收以下标准库模块。

```text
bisect  collections  collections.abc  dataclasses  enum  functools  heapq
itertools  math  operator  random  statistics  time  typing
```

面向便携版编写插件时，依赖范围使用上表及项目公开接口。Python 安装版的依赖由运行该应用的 Python 环境提供。插件的导入和搜索以当前用户权限执行，应只安装可信文件。独立进程用于故障隔离。[收录清单](../game_app/bot_protocol.py) · [打包声明](../packaging/windows/regal_banners.spec)

## 发现、超时与失败处理

- 启动后台扫描配置目录的直属 `.py` 文件，按文件名折叠大小写后的顺序探测，同序时按原文件名。已有注册或首个探测通过的文件取得该 ID。单个文件导入、版本、工厂、签名或参数校验失败后继续扫描其他文件。用 `bots` 确认注册结果，并查看控制台和 `logs/bots.log` 的诊断。
- 探测的当前时限为 3 秒。每次外部搜索采用本次 `seconds` 作为时限，未声明 `time` 时宿主使用 10 秒。计时涵盖工作进程启动、导入和搜索。取消或超时后宿主发布取消标记，先给进程 250 毫秒退出，再按需终止、强制结束并回收。
- 会话只采纳仍对应当前快照、尚未取消且通过完整验证的结果。换局、读档、悔棋、换人、重算和关闭会使相应搜索失效。失败一方保持未锁定，可用 `repeat <side>` 重试或用 `player <side> human` 改回真人。自博弈的 `pause` 停止自动结算，已启动的搜索可继续完成。
- 插件文件或目录改变后重启应用。扩展名使用小写 `.py`。在 Windows 上已复现大写 `.PY` 通过扫描后被工作进程拒绝导入。

## 宿主实现与维护

外部接入以 Python 类型和入口为契约。以下细节供维护和诊断使用。

- `game_app/bot_plugins.py` 静态检查字面量版本和最多 1 MiB 的文件，记下 SHA-256 摘要。工作进程再次按摘要检查文件，调用工厂并验证对象元数据和同步搜索接口。当前可内省的搜索签名须可接受一个位置参数。
- 每次任务使用独立临时目录，以 `request.json`、`response.json` 和 `cancel` 进行本地进程通信。JSON 消息须小于 256 KiB。请求包含任务 ID、操作、文件路径与摘要、Bot ID、阵营、回合与公开观察及参数。响应带同一任务 ID、阵营和回合，并提供状态和结果。进程协议、字段与工作进程入口由宿主一并维护。日志保留注册及错误摘要。
- 安装版使用当前解释器的 `-B -P -m game_app.bot_worker` 模式，从本应用安装位置找到工作模块。冻结版由同一 EXE 在创建 Qt 应用前分流到 `--bot-worker`。任务由会话线程池发起，Qt 线程轮询并采纳结果。[宿主接入](../game_app/bot_plugins.py) · [消息校验](../game_app/bot_protocol.py) · [工作进程](../game_app/bot_worker.py) · [冻结入口](../game_app/launch.py)
- 维护时先区分搜索对象变更、宿主内部协议变更和引擎规则变更。修改插件契约或便携版收录模块时，同步核对 `BotRegistry`、探测和执行两条路径、打包声明及冻结替身，按测试指南覆盖不合格返回、任务失效和回合保密。[测试与发行验收](TESTING.md)

跨版本兼容期、下一版 API 的迁移策略、多文件插件及第三方依赖管理留待设计。当前发行提供 Bot 接入设施，正式搜索算法另行开发。
