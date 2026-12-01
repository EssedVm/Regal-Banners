# 配置与数据目录

应用在启动时读取数据根目录里的 UTF-8 `config.toml`。可用文本编辑器修改，也可在 GUI 控制台用 `config` 查看、设置、重置或重载。调整 Bot 搜索深度和时间使用会话命令，参数默认值来自所选 Bot。[控制台命令](GUI.md#console) · [Bot 参数](BOT_API.md#公开接入接口)

## 数据根目录

| 启动方式或平台 | 根目录 |
| --- | --- |
| Python 安装，显式指定 | GUI 和初始化入口均接受 `--data-dir PATH`。路径展开 `~` 后须为绝对路径，含空格时在终端中加引号。 |
| Python 安装，Windows 默认 | Windows Local AppData Known Folder 下的 `Regal Banners`。系统查询失败时取有效的绝对 `LOCALAPPDATA`，否则取 `~/AppData/Local/Regal Banners`。 |
| Python 安装，macOS 默认 | `~/Library/Application Support/Regal Banners`。 |
| Python 安装，Linux 默认 | 绝对 `XDG_DATA_HOME` 下的 `Regal Banners`。未设置或给出相对值时用 `~/.local/share/Regal Banners`。 |
| Windows 便携版 | 实际运行的 `Regal Banners.exe` 所在目录。通过搬移整个解压目录切换位置。显式传入 `--data-dir` 会被拒绝。 |

初始化创建 `saves/`、`bot/`、`logs/`，并在配置缺失时生成完整默认模板。三个初始目录始终按数据根创建。自定义 `save.directory` 由默认存档操作按需创建，自定义读取和 Bot 目录应先建好。外部插件诊断写入数据根下的 `logs/bots.log`。本程序随包的 SVG 等资源从安装包读取。Windows 便携目录中的默认配置和空目录在解压时即有。[路径选择](../game_app/paths.py) · [初始化](../game_app/bootstrap.py) · [便携版搬移与升级](../README.md#portable-data)

<a id="settings"></a>

## 全部选项与默认值

普通选项在表中使用 `表名.字段名`。例如 `board.orientation` 写在 TOML 的 `[board]` 下，字段名为 `orientation`。手工编辑时可省略普通项，程序补用各项默认值。根字段 `config_version = 1` 标识文件格式，须为整数 `1`。它由配置读写逻辑维护，控制台的 `config get`、`set` 和 `reset` 仅接受普通选项。

| 键 | TOML 默认值 | 类型与用途 |
| --- | --- | --- |
| `rules.king_respawn_turns` | `5` | 正整数。国王离场到最早可部署的回合差。 |
| `rules.piece_respawn_turns` | `10` | 正整数。其他棋子离场到最早可部署的回合差。 |
| `rules.max_commands` | `8` | 正整数。国王在场时每方的每回合命令上限。 |
| `rules.king_absent_penalty` | `4` | 非负整数，须小于最大命令数。国王离场时从命令上限扣除的数量。 |
| `rules.first_flag_turn` | `10` | 非负整数。指定首次刷新旗帜的回合末。设为 `0` 则在标准开局生成四面旗。 |
| `rules.flag_refresh_interval` | `8` | 正整数。首次刷新后，每隔多少回合再次判定刷新。 |
| `rules.max_turns` | `100` | 至少为 `2` 的整数。结算完该编号的回合后结束对局。 |
| `rules.max_deaths` | `64` | 正整数。双方累计离场数达到或超过此值时，在本回合完整结算后结束对局。 |
| `save.directory` | `"saves"` | 路径字符串。默认存档的目录，也是另存为对话框优先打开的目录。 |
| `load.directory` | `"saves"` | 路径字符串。`load default` 打开文件对话框时的初始目录。 |
| `bot.directory` | `"bot"` | 路径字符串。启动时扫描其中的直属 Python 插件。修改目录或插件后须重启。 |
| `animation.enabled` | `true` | 布尔值。启用回合结算和历史切换动画。 |
| `animation.stepped` | `true` | 布尔值。按结算阶段与优先级播放。`false` 时，公开命令后，同时播放该回合全部行动和结果。 |
| `animation.speed` | `1.0` | 有限正数。时长按倍率反向变化，`2.0` 对应一半时间。 |
| `board.orientation` | `"white"` | `white` 或 `black`，指定棋盘底部的阵营。 |
| `board.coordinates` | `true` | 布尔值。显示行列坐标。 |
| `board.history_orders` | `true` | 布尔值。观察历史时显示该回合已公开的命令标记。 |
| `board.tooltips` | `true` | 布尔值。悬停时显示棋子信息。 |
| `console.history_limit` | `1000` | 正整数。公共区和两方的私密区各有这一输入历史上限，每区总记录条目还受 `max(30, 4 × history_limit)` 限制。 |
| `hotkey.commit` | `"Space"` | 单键。提交当前方草稿。 |
| `hotkey.clear` | `"Shift"` | 单键。清空当前方草稿。 |
| `hotkey.back` | `"A"` | 单键。向后浏览历史。 |
| `hotkey.forward` | `"D"` | 单键。向前浏览历史。 |

路径项使用非空白且无空字符（NUL）的字符串，允许普通相对路径、绝对路径与 `~`。相对路径以配置文件所在目录为基准。版本化 TOML 在 Windows 上拒绝 `C:Archive` 与 `\Archive` 这样的部分锚定路径。含反斜杠的 Windows 路径在 TOML 中可用单引号字面量，在控制台中用双引号括住含空格的参数。布尔选项使用 `true` 或 `false`，数值在 TOML 中直接写入。控制台对布尔和朝向的文字取值允许大小写混用。[取值校验与模板](../game_app/config.py)

```toml
config_version = 1

[rules]
king_respawn_turns = 5
piece_respawn_turns = 10
max_commands = 8
king_absent_penalty = 4
first_flag_turn = 10
flag_refresh_interval = 8
max_turns = 100
max_deaths = 64

[save]
directory = 'saves/archive'

[animation]
speed = 2.0

[hotkey]
commit = "Space"
clear = "Shift"
back = "A"
forward = "D"
```

`[rules]` 在启动标准新局或执行 `new standard` 时生效。本局采用的数值存入局面与回放；读档和 `new current` 沿用所选局面的数值。例如，首次设为 `0`、间隔设为 `3`，则开局生成四面旗，此后在第 3、6、9……回合末检查刷新。首次刷新回合也可以超过最大回合数，此时标准新局在首次刷新前结束。

## 修改、重载与恢复

快捷键使用英文键名字符串。支持 A–Z、0–9、可打印的 ASCII 标点、F1–F35，以及下列名称。字母和名称忽略大小写，写入使用规范形式。主键盘和小键盘回车均为 `Enter`，读取时也接受 `Return`；`Control` 是 `Ctrl` 的别名。

- 空格及修饰键：`Space`、`Shift`、`Ctrl`、`Alt`、`Meta`、`AltGr`。
- 编辑及导航：`Backspace`、`Delete`、`Insert`、`Home`、`End`、`Left`、`Right`、`Up`、`Down`、`PageUp`、`PageDown`。
- 其他键：`CapsLock`、`NumLock`、`ScrollLock`、`Pause`、`Print`、`Menu`。

`Tab` 和 `Esc` 保留。每个操作必须有一个独占的单键，组合键、多段序列和数字 ID 均无效。将操作绑定回自身当前键有效。旧配置缺少整表或个别项时使用默认值；冲突检查包含这些补入的默认值。

例如，输入 `config set hotkey.commit` 后按回车，或直接输入 `config set hotkey.commit Enter`。设置、重载及重置成功后，下一次按键即使用新绑定。单项重置若会与其他操作冲突，也会报错。交换两个绑定可在文件中同时编辑两项，再用 `config reload` 一次加载。校验或写入失败时继续使用原有绑定。[GUI 操作](GUI.md#快捷键与输入焦点)

1. 手工编辑后保存，再在控制台输入 `config reload`。配置文件整体验证成功后才切换内存值。未知字段、节、格式版本或非法值会报出原因。运行中沿用上一次有效配置，首次启动失败时 GUI 使用默认设置并在控制台提示。
2. 用 `config set <key> <value>` 或 `config reset <key>` 修改文件中的对应项。全量重置用 `config reset all`，按提示确认。TOML Kit 局部编辑保留手写注释和排版。如果磁盘版本已改，先结束外部编辑，再重载并重试。棋盘和控制台在刷新时用新配置，动画参数在创建下一次过渡时取得，Bot 目录由启动时的扫描读取。
3. 运行中误删配置，重载会用最近一次成功读取或写入的内容恢复。已有版本的符号链接可以读取，应用内写入与自动迁移需要普通文件。可编辑链接的目标文件后重载。

无 `config_version` 的 TOML 会按旧格式校验。Windows 迁移可将从配置位置能确定目标的同盘盘符相对路径和当前盘根相对路径转换为绝对路径，其他无法确定的路径需先手工改正。校验通过后，以字节原样备份为 `config.toml.bak` 或空闲的 `.bak.N`，再写入版本字段。内容相同的已有普通文件备份可在重试时复用。迁移失败时查看诊断，保留原件及已有备份后修正再试。

## 维护配置定义

- 普通选项在 `game_app/config.py` 的 `SETTINGS` 定义类型、默认值和英文说明，`Config.schema`、控制台列表和 `default_config_toml()` 共用此定义。新增选项时核对 `Setting.parse()` 对 TOML 原生值和控制台文本的解析。按需修改实际消费位置、上表与回归覆盖。初始化和便携发行均使用同一模板。
- `CONFIG_VERSION` 独立管理。修改文件结构时，检验旧文件读取、迁移备份、重试和不支持版本的诊断。更新内存值须在校验及磁盘发布均成功之后。
- `game_app/_config_files.py` 协调应用实例的跨进程锁及文件发布。缺失文件用独占创建，已有文件用同目录临时文件替换。Windows 保持禁止并发写入的读取句柄，核对内容和文件身份、复制 DACL，再用 `FileRenameInfoEx` 单步发布。外部工具的 POSIX 式名称替换仍可能与最后的身份检查发生竞争。Linux 和 macOS 使用原子交换并核对换下的文件，遇到冲突尝试还原，并在必要时报告另行保留的副本。文件系统缺少所需操作时将报告失败。[配置持久化](../game_app/config.py) · [平台文件操作](../game_app/_config_files.py)
- 改动后验证模板和 schema 一致、缺项取默认、并发修改、外部编辑、文件被占用、符号链接和迁移失败时的保全。实际平台验收见 [测试与验收](TESTING.md)。
