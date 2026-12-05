# 测试与验收

在仓库根目录运行测试，并记录所用提交、操作系统、Python、Qt、命令和结果。改动涉及输入、存档、配置或发行时，用实际用户入口复验。规则回归最低范围见 [形式化规则第 14 节](RULES.md#14-必测边界案例)。

## 自动化测试

使用 Python 3.12 或更新版本。需要 Qt 时选用有对应 PySide6 Essentials wheel 的解释器。以下示例使用 PowerShell 和已进入的开发虚拟环境。

```powershell
python -m pip install -e ".[gui,test]"
$env:QT_QPA_PLATFORM = "offscreen"
python -B -m pytest -q -ra -p no:cacheprovider
Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
python -B -m pytest -q -ra -p no:cacheprovider tests/gui/test_widgets.py
```

第一轮用 Qt 离屏插件运行全套，第二轮在原生桌面会话验证窗口控件。仅验证独立引擎和会话时，在新的无 Qt 环境安装 `python -m pip install -e ".[test]"`，运行 `python -B -m pytest -q tests/engine tests/game_session`。应用层可用 `[app,test]` 执行无 Qt 的初始化、配置和插件测试，涉及实际 Qt 目录对照的用例需要 Qt。

| 测试位置 | 重点 |
| --- | --- |
| `tests/engine/` | 各阶段的结构校验和确定性结算，重复落点、同级争格、集火和占领、旗帜、特殊行动及终局。包含固定种子的整局模拟和新旧存档回归。 |
| `tests/game_session/` | 草稿固定、提交不串方、历史游标、悔棋、替换回放与失败保全。覆盖 Bot 参数、任务取消、迟到结果、无效提交及搜索提交失败后的重试。 |
| `tests/game_app/` | 数据根选取、初始化、配置读写、迁移、并发失败、符号链接和输出编码。外部 Bot 测试启动真实工作进程，覆盖加载、工作目录冲突、消息、超时、取消和故障恢复。 |
| `tests/gui/test_controller.py` | 命令、隐藏与权限、确认、轮询、取档、历史及 Bot 自博弈门控。 |
| `tests/gui/test_animation.py` | 正逆向时间轴、事件先后、得分、动画帧投影及完整端点。 |
| `tests/gui/test_widgets.py` | Qt 控件、鼠标点击和拖放、部署、升变键盘选择、下令交接、历史选择、播放与标准双人完整对局。快捷键用例验证真实命令分发、自动重复、焦点、模态窗口、重绑定及配置变更。 |
| `tests/release/` | 发行脚本的许可检查和输出编码回归。完整 ZIP 需要另行构建并运行。 |

Windows 原生符号链接用例需要可创建文件符号链接的账号。遇到权限跳过时可在有权限的环境运行 `python -B -m pytest -q tests/game_app/test_config.py -k native-link`。涉及平台文件替换的改动，在对应 Windows、Linux 或 macOS 文件系统复验两个应用进程与外部编辑器的竞争。必要时在测试目录中断写入进程，核对目标文件可完整读取并检查恢复副本。

<a id="engine-cli"></a>

## 引擎 CLI 与接口复现

安装引擎后在一个空的可写目录执行。标准开局的白方 `e2` 士兵 ID 为 13。

```powershell
python -m engine new --save start.toml
python -m engine show start.toml
python -m engine legal white --state start.toml --piece 13
'[{"piece_id": 13, "action": "MOVE", "target": "e4"}]' | Set-Content -LiteralPath white.json -Encoding ascii
python -m engine turn start.toml --white '@white.json' --black '[]' --save next.toml --record game.toml
python -m engine replay game.toml
```

核对 `next.toml` 为第 2 回合、白方士兵在 `e4`，且回放报告 `Verified 1 turns.`。在已安装环境也用 `regal-banners` 执行同一入口。改动涉及序列化时，验证当前版本局面与回放的规则参数、分组刷新历史和重放结果，同时检查旧 JSON 拒绝、可选摘要、非标准起点、逐回合单次重算和 [协议示例](SAVE_FORMAT.md)。公开 Python 示例见 [架构](ARCHITECTURE.md#独立引擎入口)，外部程序示例见 [Bot 接口](BOT_API.md#安装并试运行)。

## 原生桌面验收

使用隔离的可写数据根。Python 安装版通过 `--data-dir` 指向该路径，便携版使用独立的解压目录。用真实窗口检查下列流程，固定可重复的命令或存档并记录实际反馈。

| 场景 | 操作与通过条件 |
| --- | --- |
| 安装与显示 | 从安装环境以仓库外目录启动，确认标准双人开局、13 个 SVG 可用。检查默认尺寸、最小尺寸、高 DPI、棋盘朝向与点击坐标，以及离场区、控制台及谱面滚动。 |
| 真人下令与保密 | 用 README 的开局示例先提交白方、再提交黑方，核对只结算一次。交接前后查看棋盘标记、命令数、输出滚动和方向键历史，确认只暴露当前方草稿。实际结算后用 `inspect 1` 查询双方提交。完成一场有得分的固定对局，核对终局和赛后操作。 |
| 下令边界 | 对选中与拖放分别验证移动、拾旗、部署、易位、士兵换位、吃过路兵和升变。取消升变应保留旧草稿。检查鼠标重复撤销、文字重复保持、同方隐含落点冲突，以及强制部署已进入草稿、清除后不能直接提交。 |
| 控制台与历史 | 逐项执行 `help` 中的命令，核对默认参数、大小写、带空格路径、错误和确认取消。浏览起点、非标准回合编号、相邻和跨多回合位置、谱面点击和 `view live`。从早期观察位置悔棋，确认只撤销真实末回合。 |
| 两种输入状态 | 开局输入文字，长按 Tab 后松手，确认只切换一次且文字仍在。依次点击提示符行、棋盘、离场区、谱面、控制台输出，核对焦点。在棋盘用 Shift 清草稿、Space 锁定、A/D 浏览。观察中再按 Space，核对与手输相同的拒绝提示。 |
| 监听与窗口 | 输入 `config set hotkey.commit` 后保持回车按下，应仍等待新键。尝试点击棋盘、按 Tab、D，再按 Esc，核对草稿及文件保持原状。再次监听并按 Enter，确认立即生效且重启后仍有效。监听中切换应用、最小化及打开退出确认，核对取消和焦点恢复。选档和退出框内检查 Tab 遍历；升变面板用 Tab 循环，再用 Space 或 Enter 确认。 |
| 动画与谱面 | 用有阻挡、集火、离场及占领的回放正放再倒放，核对实际受击棋子、优先级、旗帜、比分和两端快照。检查分步、整回合及停用动画时的正式结果一致。播放中导航或确认换局，窗口应清除旧帧。核对谱面筛选、空回合条目和完整日志。 |
| 存取档与新起点 | 在观察模式各存 `position` 和 `game` 再读取，分别核对历史单快照和真实对局。覆盖取消、损坏、旧档拒绝、另存为和默认重名。对实时、历史和终局快照用 `new current`，核对奇偶、得分、旗帜时钟、部署及特殊行动剩余时间。 |
| 配置 | 对照 `config` 输出与默认模板，手改后重载，再验证 set／reset 的持久化、注释和非法值回退。覆盖文件被删除、并发修改、无版本迁移和重启后的 Bot 目录。 |
| Bot 调度 | 安装测试插件，确认发现、参数范围、真人与 Bot 对局、双 Bot 的 `step`、`run`、`pause`。在观察、动画或确认中检查结算被门控，搜完的有效结果可以等候。换局、读档、悔棋或换人后检查旧结果被丢弃，超时或非法提交后可重试。 |

## 发行构建与放行

### Python 安装包

按 [README 的构建命令](../README.md#build) 生成 sdist 和 wheel。核对 sdist 中的文档、测试及 Windows 构建输入，并从 sdist 重建 wheel。检查 wheel 的四个包、三个安装入口，以及 `gui/assets/` 的素材与说明。在干净环境安装实际 wheel，切换到仓库外依次复验。

1. 基础包能运行 `python -m engine` 及 `regal-banners`，并完成一次 CLI 回放校验。
2. 安装 `[app]` 后能运行 `regal-banners-init --data-dir PATH` 和 `python -m game_app.bootstrap --data-dir PATH`。比较生成的配置、目录及重复初始化后的原配置。
3. 安装 `[gui]` 后能运行 `regal-banners-gui` 和 `python -m gui`。在原生窗口检查棋子和旗帜，从安装位置之外验证单文件 Bot 的发现、搜索和本地对局。

### Windows x64 便携发行

在 Windows 11 x64、Git 和 64 位 CPython 3.12.14 环境执行。构建脚本从 `HEAD` 归档源码，因此先提交准备发行的改动。

```powershell
python packaging/windows/build_release.py
```

构建器用锁定的 Windows wheel 创建独立环境，先构建 sdist，再从 sdist 构建 wheel。安装同批 wheel 后用 PyInstaller 的目录模式冻结 Qt、SVG 和插件工作入口，最后组装 ZIP。预先在可访问依赖的环境运行 `pip download`，带 `--only-binary=:all: --require-hashes -r packaging/windows/requirements.lock.txt -d <wheelhouse>`。离线构建时将该目录传给 `--wheelhouse`。如果 Windows 解包 Qt wheel 时触发路径长度限制，用 `--output` 选择较短的产物根目录，构建临时环境也会建在其中。

默认产物在 `dist/<版本>-<提交前 12 位>/`。核对 `build.json` 的提交、Python、平台和工具依赖记录，按 `SHA256SUMS.txt` 对 ZIP、wheel、sdist 和构建记录逐个计算 SHA-256。核对 ZIP 根目录中的 `README.md`、`docs/`、`CHANGELOG.md`、`LICENSE.md`、配置和空数据目录，以及 `_internal/` 中的运行库、SVG 和许可原文。在资源管理器中用小图标和大图标查看 EXE，确认均能辨认白主教和旗帜。[构建实现](../packaging/windows/build_release.py) · [锁定文件](../packaging/windows/requirements.lock.txt) · [许可声明](../LICENSE.md)

在真实 Windows 桌面会话将 ZIP 路径和一个尚不存在的可写目录传给验收脚本。

```powershell
python packaging/windows/verify_portable.py "dist/<版本-提交前12位>/Regal-Banners-0.4.0-windows-x64.zip" "C:\验收\王旗 便携"
```

脚本检查 ZIP、资源、许可和原生窗口，在中文含空格路径内复验配置、双真人一回合和存取档。它搬移目录并从另一工作目录启动，检查相对和绝对路径、冻结 Bot 的收录模块、搜索与超时重试，以及分目录升级、旧配置备份、迁移失败保全和重试。脚本保留验收目录供复查。[验收脚本](../packaging/windows/verify_portable.py)

正式放行还需用普通用户在断网、无预装 Python 的干净 Windows 11 x64 上运行最终 ZIP。验收双击启动、离线资源、程序搬移、实际旧版数据的手动升级、失败后回退，以及新旧版并存。检查原数据的文件哈希。开发机中限制 `PATH` 的验收可用于核对冻结运行时，干净系统验收另行记录。[便携版数据管理](../README.md#portable-data)

## 版本记录的追溯

变更摘要见 [CHANGELOG](../CHANGELOG.md)。0.3.0 的原阶段需求、审查细节和历史实测记录仍可从 `1b2bcf0` 的 `docs/` 读取，例如 `git show "1b2bcf0:docs/重构-最终修复.md"`。核对当前改动时使用对应代码和本页的可复现验收步骤。
