# 王旗（Regal Banners）规则引擎

`engine` 是《王旗》规则 v1.1 的 Python 实现，提供双人同步结算、合法命令查询、结构化事件、存档与回放。引擎运行时只使用 Python 标准库。[形式化规则 v1.1](docs/王旗-形式化规则-v1.1.md)

## 安装和测试

需要 Python 3.12 或更高版本。在仓库根目录运行：

```sh
python -m pip install -e ".[test]"
python -m pytest -q
```

只使用引擎时可安装 `python -m pip install -e .`。测试包括规则边界、存档和回放、命令排列顺序，以及八个固定种子的完整对局。可用 `python -m pytest -q tests/engine/test_random_games.py -k 124` 单独运行种子 124。

## Python API 示例

```python
from engine import Action, Command, Side, get_observation, new_game, resolve_turn, validate_commands

state = new_game()
white = [Command(state.board["e2"].piece_id, Action.MOVE, "e4")]
black = [Command(state.board["d7"].piece_id, Action.MOVE, "d5")]

for side, submission in ((Side.WHITE, white), (Side.BLACK, black)):
    observation = get_observation(state, side)
    print(side, observation.command_limit)
    assert validate_commands(observation.state, side, submission).valid

result = resolve_turn(state, white, black)
assert result.state.turn == 2 and state.turn == 1
for event in result.events:
    print(event.kind, event.piece_id, event.origin, event.target)
```

| 接口 | 用途 |
| --- | --- |
| `new_game()`、`get_observation(state, side)` | 创建开局及取得公共快照、当回合命令上限和强制国王部署命令。 |
| `get_command_limit(state, side)`、`get_required_deployment(state, side)` | 查询该方的回合开始约束。 |
| `get_legal_commands(state, side)`、`get_piece_legal_commands(state, piece_id)` | 查询单条命令和具有实际作用的升变选项。传入 `include_ignored_promotions=True` 可枚举带无效应升变字段的等价命令。 |
| `validate_commands(state, side, commands)` | 验证完整命令集合，返回带错误代码、命令索引和棋子 ID 的问题列表。 |
| `resolve_turn(state, white_commands, black_commands)` | 返回新快照、结算事件和逐条执行结果。若提交非法，抛出含两方验证结果的 `InvalidCommandsError`。 |
| `get_game_result(state)`、`evaluate_game_end(completed_turn, death_count, score)` | 读取终局结果，或独立计算已结算回合的终局判定。 |

`Command.target` 使用小写坐标 `a1`～`h8`。`PICK_FLAG` 的目标由棋子所在格确定，`target` 留空。`CASTLE` 指定国王终点，`PAWN_SWAP` 指定另一枚士兵在回合开始时所在的格子。升变选项使用 `PieceType`。单条命令合法后，仍可能因为路径、目标或同级冲突在执行时失败。可从 `TurnResult.command_results` 读取 `success` 与 `reason`。

`GameState` 的棋子和旗帜映射是只读的。`state.board` 以坐标查找在场棋子，`state.flag_position(flag_id)` 会跟随携带者返回棋盘位置。可保留原快照、用不同命令反复模拟、按值比较状态，或比较 `state_to_dict` 的字段。终局快照保留最后完成的回合编号。

## 存档与回放

```python
from engine.serialization import load_replay, new_replay, record_turn, replay_game, save_replay, save_state

recording, result = record_turn(new_replay(state), white, black)
save_state(result.state, "state.json")
save_replay(recording, "game.json")
assert replay_game(load_replay("game.json")) == result.state
```

此示例沿用上一节的 `state`、`white` 和 `black`。用 `load_state` 恢复普通存档。`record_turn` 每次返回更新后的回放记录和当回合结果，可从开局或已有快照开始记录。JSON 存档和回放都包含格式版本 `1` 与规则版本 `1.1`。回放保存初始状态、双方锁定的命令、逐回合事件及最终状态，`replay_game` 会逐回合核对事件并比较完整的最终状态。

## 命令行调试

以下命令创建开局、查看白方 e2 士兵的命令、结算一回合、读取下一状态并验证回放。

```sh
python -m engine new --save start.json
python -m engine legal white --state start.json --piece 13
```

将以下内容保存到 `white.json`。

```json
[{"piece_id": 13, "action": "MOVE", "target": "e4"}]
```

```sh
python -m engine turn start.json --white '@white.json' --black '[]' --save next.json --record game.json
python -m engine show next.json
python -m engine replay game.json
```

`turn` 接收 JSON 数组或 `@文件路径`，输出该回合的事件和棋盘。继续使用 `next.json` 和同一个 `--record` 文件逐回合运行，直至终局。安装后也可用 `regal-banners` 调用同一入口。

## 后续接入

GUI 与 Bot 各自从 `engine` 导入 API。上层对局控制器将同一快照的观察分别交给双方，独立验证并保存提交，等双方锁定后调用一次 `resolve_turn`。GUI 可按事件顺序更新显示，Bot 可从任意快照分支模拟。`Observation` 只包含公共状态和请求方的提交约束，秘密提交由上层控制器保管。
