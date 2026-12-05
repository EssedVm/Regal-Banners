# 《王旗》规则 1.4 存档协议

游戏存档使用 UTF-8 TOML 和 `.toml` 扩展名。每份文件描述一份完整起始快照，以及从它开始已经结算的回合。GUI 的 `save position` 保存所见正式局面，`save game` 保存真实对局。CLI 的 `show`、`legal --state`、`turn` 读取重建后的末点。旧 JSON 磁盘存档会报错。

## 示例

以下文件可直接加载。第一回合双方士兵双步，第二回合双方都提交空集合。程序保存时还会追加历史摘要。

```toml
format = "regal-banners"
rules_version = "1.4"

[rules]
king_respawn_turns = 5
piece_respawn_turns = 10
max_commands = 8
king_absent_penalty = 4
first_flag_turn = 10
flag_refresh_interval = 8
max_turns = 100
max_deaths = 64

[position]
completed_turn = 0
score = [0, 0]
deaths = [0, 0]
scored_flag_baseline = 0
flag_clock_offset = 0
pieces = '''
1. R3a1 2. N3b1 3. B3c1 4. Q3d1 5. K1e1 6. B3f1 7. N3g1 8. R3h1
9. P4a2 10. P4b2 11. P4c2 12. P4d2 13. P4e2 14. P4f2 15. P4g2 16. P4h2
17. R3a8 18. N3b8 19. B3c8 20. Q3d8 21. K1e8 22. B3f8 23. N3g8 24. R3h8
25. P4a7 26. P4b7 27. P4c7 28. P4d7 29. P4e7 30. P4f7 31. P4g7 32. P4h7
'''
moved = []
castling_rights = [1, 5, 8, 17, 21, 24]
double_step_bonus = []
en_passant = []
flags = ""

[replay]
orders = '''
1. e2-e4
   d7-d5
2. --
   --
'''
```

该示例的 `history_hash` 为 `68adabf751fc4f9890f02d98097bd4bdfdcb2413aaaf2afb35a3b695aad79854`。

## 起点与规则

文件头及三个表均为必需，顺序按示例规范写出。读取按键名识别。唯一的可选表是末尾的 `[integrity]`。根键 `format`、`rules_version` 是示例中的固定字符串。八项规则均为必填整数。复活延迟、最大命令数、刷新间隔和最大离场数均大于零；首次刷旗回合非负；国王离场惩罚非负且小于最大命令数；最大回合数至少为 2。

| position 键 | 类型 | 读取方式 |
|---|---|---|
| completed_turn | 非负整数 C | 已完成边界，等于历史起点标签。若 C 达到最大回合数或离场总数达到上限，按比分恢复胜负或平局，turn=C；其余局面 turn=C+1。恢复的 turn 须在 1..max_turns。 |
| score、deaths | 各两个非负整数 | 白在前，黑在后。总离场数 D 为两方之和。 |
| scored_flag_baseline | 非负整数 B | 重开时已得分旗帜数。若当前得分旗数为 F、双方总分为 S，则 B≤F 且 F−B≤S≤F−B+D。 |
| flag_clock_offset | 非负偶数 O | 结算第 t 回合时按 t+O 判定刷旗；起点已完成的旗帜时刻为 C+O。 |
| pieces | 字符串 | 固定 32 枚，包括离场者，每枚恰好一次。 |
| moved、castling_rights | 整数数组 | 分别列出部署后已移动及仍有易位资格的 ID。离场棋子的移动标志也保留。易位资格只可属于仍在初始格且未移动的原始王车。 |
| double_step_bonus | 整数数组 | 列出持奖励的在场普通兵。有效回合为 C+1 与 C+2 中的奇数。 |
| en_passant | 整数数组 | 每个 ID 指向在场的基础士兵，可以已经升变。落脚格为当前位置，经过格为逆其前进方向一格；经过格须唯一且在棋盘内，C+1 必须是偶数有效回合。 |
| flags | 字符串 | 所有旗按生成史记录；无旗写空串。下一旗号等于旗数加一。 |

集合数组按 ID 升序写，拒绝重复或未知 ID。白方底线与兵行依次为 1–8 和 9–16，黑方底线与兵行依次为 17–24 和 25–32，每行从 a 至 h。基础棋种及初始格见上例。基础王耐久上限 1，基础兵 4，其余 3，升变后仍按基础身份恢复上限。

每条棋子记录为“ID、句点、空格、当前棋种、单个耐久数字、位置”。位置为棋格或最早可部署的正整数回合。例 `25. Q4c3` 是升变在场兵，`25. P018` 是零耐久、最早第 18 回合可部署的离场兵。离场时棋种须为基础类型；在场同格最多一子，耐久从 1 到上限。保留完整资格回合，即使已经过期。离场资格回合不得晚于 C 加复活延迟；偏移为零时不得早于延迟加一，偏移非零时不得早于 1。

每条旗记录为“ID、句点、空格、出生格、状态及参数”。`c4Gd4` 表示出生 c4、在地面 d4；`c5C25` 表示出生 c5、由 25 号子携带；`f4P` 待返，`f5S` 已得分，后两者无参数。旗号连续始于 1，同组出生格从次要格起交替，上一面须已得分方可生成下一面。地面旗不能重叠；每枚棋子最多携带一旗，须在场且回合边界时位于己方本土以外。棋子和旗按 ID 排序，每行最多八条。[正式规则及完整不变量](RULES.md#13-引擎状态与命令数据契约)

## 命令

`replay.orders` 为字符串。空字符串表示零回合，可保存已经终局的快照。其余每回合两行，第一行为“编号、句点、空格、白方命令”，第二行三个空格后写黑方命令。回合从 C+1 连续编号。每侧按发起者 ID 升序写，以逗号和空格分隔；读取时两侧各自在同一起点棋盘上解码并排序。单独的 `--` 表示该侧零条命令；两侧均为空仍须写两行，且仍结算这一回合。

| 意图 | 例 | 对象中的目标 |
|---|---|---|
| MOVE | e2-e4 | e4 |
| ATTACK | d4xe5 | e5，吃过路兵时写经过格 |
| PICK_FLAG | d4+ | 空；d4 标识发起者 |
| DEPLOY | #12@e2 | e2；离场者用永久 ID |
| CASTLE | O-O、O-O-O | 本方国王的 g 或 c 文件落点 |
| PAWN_SWAP | a3~a2 | 伙伴的回合开始格 a2 |

六类命令都可追加 `=Q`、`=R`、`=B` 或 `=N`，并区分显式 `=Q` 与省略。保留合法但未成功的意图及强制部署，解析后用引擎验证整批提交。执行失败与非法提交是不同结果，后者拒绝读档。

## 历史摘要与人工编辑

可选表仅允许字符串键 `history_hash`，值为 SHA-256 的 64 位小写十六进制表示。程序写盘时总会生成。摘要输入为以下 **JSON 记录的 UTF-8 字节流**，每条独占一行并以一个 LF 字节结束，包括末条。对象键递归按字典序排列，数组保序，紧凑分隔符为逗号和冒号，字符串使用原始 Unicode，枚举用其字符串值，空值为 JSON null，布尔为 true/false。无 BOM。

1. 起点记录含 `rules_version` 和 `initial_state`。后者为内部 `state_to_dict` 的完整内容，去掉信封键 `format`、`version`、`rules_version`。其中 `rules` 含本局八项值。零回合也包含整条起点记录。
2. 每回合记录含整数 `turn`、`orders`、`state`、`events`、`command_results`。orders 是含 `WHITE`、`BLACK` 两个数组的对象，各按发起者 ID 升序；命令对象含 `piece_id/action/target/promotion` 四项，包括空值。state 为同样去除信封后的回合结束完整快照。
3. 快照中的棋子和旗是按 ID 升序的完整字段对象数组；窗口按士兵 ID 排列；分方计数为含 `white/black` 的对象。事件使用 `event_to_dict` 的全部模型字段，保留空值；命令结果含 `side/command/priority/reason`。两种结果数组均采用引擎返回次序。摘要定义集中在 [integrity.py](../engine/integrity.py)，完整字段在 [models.py](../engine/models.py)。

人工改变起点、规则或命令后可删除摘要键（或整个可选表）。空表有效。加载仍会检验完整状态、每回合编号、每方命令及终局边界；重新保存即产生新摘要。改动注释、TOML 排版或合法侧内排列不会改变摘要。有摘要时不匹配即拒绝安装。摘要用于核对语义一致性，不提供签名认证。

## 维护与失败处理

[notation.py](../engine/notation.py) 管理文本记法，[state_codec.py](../engine/state_codec.py) 管理原生状态约束和 Bot/CLI 字典，[serialization.py](../engine/serialization.py) 管理原子写入、TOML 结构和正式历史重建。改动公开字段时同步检查摘要投影、规则版本及 Bot 契约。未知键、缺失键、类型错误、非法身份或资格、非法命令、跳号、终局后的记录和无效摘要均拒绝加载。文件验证完成后才交给会话安装。写入使用同目录临时文件再替换目标。[测试方法](TESTING.md)
