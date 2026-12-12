# WittyCode 项目概况

2026-11-11 从 `AGENTS.md` 拆出来的项目信息，文字照原样搬过来，没有改写。代理的硬约束在 `AGENTS.md`，命令和环境在 `docs/development.md`；文中「某某」一条指 `docs/knowledge.md` 里的条目。

## 产品原则

- 助手文字和阶段结果始终醒目；工具调用保持用户选定的显示：每个活动组收成一行（可展开），回答文字在组之间，轮末显示用时和步数。

## 是什么

WittyCode 是 Windows 上的编程代理桌面应用。Electron 承载 React 页面，通过受限桥连接 Python 服务。同一套界面和记忆供各绑定使用。自有代理循环跑 ChatGPT 订阅或配置的 API Provider，不依赖其他代理程序；Devin 和 Factory 是可选原生后端。README、Roadmap 各有中英版本，演示不用真实对话。

执行入口在 `core/harness/runtime.py`：每次尝试绑定一个任务，走模型流或委托原生整轮执行。OpenAI 传输、登录与线格式在 `core/provider/openai/`；Session 保有历史、换绑和持久化检查点，Fusion 在 Harness 外处理派工与验收。换引擎保留同一逻辑会话，通过 `core/prompt/handoff.py` 交接文字。

应用名是 **WittyCode**（窗口标题、设置目录 `%APPDATA%\WittyCode\`、`WittyCode.log`、`WittyCode.pyw`、AppUserModelID `WittyCode.app`）；Python 包是 `desktop/`。应用原名 droid-desk，改名前的设置在 `%APPDATA%\droid-desk\settings.json`，第一次启动时复制（不移动、不删除）到新位置（`desktop/setting/profile.py` 的 `LEGACY_APP_DIR`）。

## 模块图

| 位置 | 作用 |
| --- | --- |
| `desktop/frontend/` | 界面的全部：React 19 + TS + Vite + zustand。所有用户动作在 `src/store.ts`，对 Python 的契约在 `src/bridge.ts` / `src/transport.ts`，数据结构在 `types.ts`（camelCase，和 `desktop/ui/page/viewmodel.py` 对应） |
| `desktop/ui/host/{entry,main,preload,windowBounds}.ts` | Electron 入口、原生窗口、几何状态和受限 preload；独立设计预览没有应用桥。 |
| `desktop/ui/service/{entry,service,electron_platform}.py` | Python 子进程在私有 stdio 上处理请求；原生对话框由主进程处理。普通附件走核心的字节接口。 |
| `desktop/ui/media/{documents,pictures}.py` | PDFium 逐页渲染 PDF；Pillow 转换预览图片，生成缩略图及 GIF 首帧。 |
| `desktop/ui/media/video_files.py`、`desktop/ui/host/videoProtocol.ts` | 打开的文件经限长范围读取交给 Chromium 解码；页面不直接持有文件路径，关闭预览释放租约。 |
| `desktop/assembly.py`、`core/session/service.py` | 装配桌面端口并绑定具名命令（没有 AppCore）；Session 服务构建会话的各个所有者。`desktop/ui/page/bootstrap.py` 从本地显示缓存恢复首屏，不创建会话；`session/events.py` 呈现 Session 已接纳的变化，显示活动时间不写回控制器。`service/lifetime.py` 管桌面后台工作，退出时先停消费者，再关闭引擎。 |
| `core/session/{binding/registry,input/messages,title}.py`、`core/prompt/input.py` | Session 在连接前预留打开名额，按本次 transcript 交付请求的设置；恢复时核对项目、引擎和原生 ID，按原句柄提交替换。`desktop/ui/session/browse.py` 只持有本地阅读页，不连接引擎。Session 管理每个会话的排队、引导回执和首轮命名。`turn/preparation.py` 只允许同一任务嵌套准备；关闭先撤销绑定，再等准备退出并关闭句柄。`desktop/ui/sidebar/listings.py` 把各来源的摘要合并为侧栏显示行，不因被覆盖的旧读取重建缓存。出队时只发送经过复核的原消息版本；等待中编辑、撤回或换绑不会误发，回执不明不重发。`record/history.py` 用原格式保存跨引擎分段；`binding/switch_intent.py` 在候选发布前保存待选模型。读取不执行，旧选择的核对和清理只在明确提交时发生。跨引擎携带附件由 Prompt 按当前记录、目标能力和草稿总量核对。Prompt 固定用户原文和提交的附件；桌面显示排队状态、归还草稿，不因切换引擎重建逻辑身份。 |
| `core/session/` | `conversation.py` 管自有循环会话；`turn/flow.py` 连接 Harness 句柄，`view/observe.py` 只接本次观察，`checkpoint/writer.py` 有序提交，`meter/context.py` 管上下文视图。不依赖窗口、不改存档格式。 |
| `core/provider/sources.py` | 注册六个来源、引擎、模型与行前缀、显示键、权限及能力来源，随 `app.init` 发送到页面。引导是否可用以本次会话为准；Factory 的单条撤回取决于协商到 ACP v2 且输入尚未被采纳。 |
| `core/provider/acp/` | Devin、Factory 和 Antigravity 共用 `connection.py`、`session.py` 和 `turn.py` 管理原生进程、会话和回合。`events.py` 解码事件，`interaction.py` 处理提问与审批，`history.py` 重放历史。`guarded.py` 负责受控进程、原生会话、配置确认、引导和指令增量。每个后端目录提供自己的启动配置和协议扩展。 |
| `core/provider/factory/`、`core/fusion/native/` | Factory 普通会话和受控席都用 `droid exec --output-format acp`；保留 `index.py` 离线列举本地会话。实测 Droid 1.31.0 的 `session/list` 返回 ID、目录、标题、更新时间和消息数，但没有模型、创建时间及旧用量；两次启动与握手各需约 1.4–2.1 秒，同一合成记录的本地索引冷读约 6 毫秒。侧栏刷新不启动 CLI。Fusion 的 `seat.py` 绑定原生席位，`guard.py` 接入 Main 当前权限、报告与回执，`tool_bridge.py` 是私有 MCP 子进程入口。标题和无工具原生摘要分别由 `core/harness/title.py`、`core/harness/native_summary.py` 发起，摘要进程不挂载工具桥。 |
| `desktop/setting/preferences.py`、`fusion_preferences.py`、`desktop/ui/media/audio.py` | 桌面设置命令在偏好服务内校验、写盘并发布；单轮上限与工单步数分开。设置与通知共用宿主播放器，退出后不再播放迟到的试听。 |
| `core/provider/grok.py`、`desktop/setting/grok_panel.py` | Provider 持有设备登录与订阅模型资格；请求只能用该账号发现的地址与模型，不能改走 API Key。设置页只读状态，提供登录、重新打开、取消、退出按钮。 |
| `core/provider/openai/`、`desktop/setting/plan_panel.py` | `PlanSubscription` 管 ChatGPT Plan 登录、取消、切换和注销。`accounts.py`、`oauth.py`、`jwt.py`、`http.py` 管凭据存储、校验、刷新和传输。设置面板消费状态和回执，只保存启用与欢迎提示偏好。 |
| `core/session/harness_engine.py`、`core/provider/chatgpt/{models,transport}.py` | 会话引擎绑定一次执行用的传输和工具。订阅目录独立持有账号能力、速度档与上下文窗口；传输只读模型列表、流式收发模型事件，不创建会话。 |
| `core/harness/`、`core/provider/inference.py` | `attempt.py` 的回执、取消和可选派工步数都只属于本次执行，`runtime.py` 只消费中立模型事件或委托原生回合。普通单对话没有工单限额；独立的单轮设置仍在每步前读取。`command_call.py` 共享权限检查和写前检查点，`compact.py` 生成上下文候选，`switcher.py` 管候选换绑及失败回收。 |
| `core/tool/builtin_tools.py`、`core/harness/{toolset,turn_operations}.py` | Tool 组装内置操作，Harness 统一检查权限和调用工具。普通工具清单不导入桌面或 Fusion；Main 按回合绑定当前允许的工单操作与回执。扩展不能替代内置工具，钩子等待期间换绑不执行旧操作。`core/prompt/instructions.py` 生成并比较指令快照；`core/harness/planning.py` 校验计划但不授权，`rating.py` 评分不代替验收。Harness 权限不是操作系统沙箱。 |
| `core/fusion/`、`desktop/setting/expert_panel.py` | Session 和桌面通过 `core/fusion/__init__.py` 使用团队、席位、恢复、目录与偏好接口，错误经 `core/fusion/errors.py` 传递。`team/assembly.py` 装配每个会话的 Fusion 所有者（没有 FusionRuntime）。Fusion 持有专家身份、版本目录、首包上限、席位和预算；`team/registry.py` 恢复冻结工单和绑定，`recovery/ledger.py` 校验授权、等待与进度，`check/artifacts.py` 对照工单写入回执核验交付，不凭文件存在认定完成。`task/protocol.py` 与六个同名操作使用 `task/job_store.py` 的账本和注入的执行端，不依赖桌面；`plan_join` 只供协议内部使用。设置页和执行端在同一配置根按需打开同一目录；浏览目录不启动工单。`recovery/checkpoint_evidence.py` 在本地核对中断阶段，提交前复核是否还是同一工单、阶段和专家。`team/expert.py` 的存档绑定同时约束历史读取、索引准备和恢复；桌面 `history/expert_roster.py` 的缓存行只用于展示。 |
| `core/fusion/drive/`、`core/fusion/{context/map,context/inject,check/review,task/task_assemble,routing/router}.py` | 团队记录、项目地图、首包和审核计算不依赖桌面会话。项目地图按项目锁定读改写；等待用户选择后再次核对当前绑定。 |
| `core/fusion/{turn/main_turn,task/session_driver,task/work_policy,task/worker_order}.py` | Main 按回合绑定六接口，核心驱动检查授权、发起唯一一次执行、按 task/run 跟踪正式结果；`task/worker_order.py` 将已分配的会话绑定到这次投递。`core/session/binding/owned.py` 管普通会话和私有专家的创建、查找与重开。`turn/finish.py` 只在原绑定交付工单通知；旧路由和冻结计划是历史数据，不在重开时自动发模型请求、不凭预留额度生成结果。 |
| `core/provider/api/`、`core/provider/openai/` | `ApiBackend` 按当前模型配置选用 Chat Completions、Anthropic Messages、Bedrock 或 Responses；列出模型不加载流解码器。套餐与 API 的 Responses 共用 `openai/responses.py`。`sse.py` 只给帧分界，协议适配器确认终态并产生 `inference.py` 的中立事件。`core/prompt/history.py` 提供可回放消息和工具图片的有界视图，不要求启动 Harness。 |
| `core/importer/`、`desktop/ui/panel/import_panel.py` | 导入器只读选中的来源，扫描和预览不写入。确认后由 `core/memory/import_target.py` 创建笔记，或由 `core/session/record/import_target.py` 保存会话，不覆盖已存在的记录。撤销只适用于本次进程导入且未被修改的笔记。桌面收到写入回执后才更新项目和侧栏。 |
| `core/memory/` | 各引擎共用的长期记忆（笔记）：`store.py`（`MemoryStore`：Markdown 笔记 + `journal.jsonl` + SQLite FTS5 索引，进程间用字节锁，不物理删除）、`safety.py`（密钥过滤）、`server.py`（手写 stdio MCP 服务，5 个工具，**每个会话一个子进程**）、`launch.py`（`MemoryLaunch`：服务命令 + 新会话开头的标题清单）、`run_index.py` 管 run → 会话的来源映射；`desktop/ui/panel/memory_view.py` 转为页面数据，`desktop/ui/panel/memory_panel.py` 管页面订阅、命令与通知、`capture.py`（消息里明确说「记住…」时应用自己写笔记，不用模型）、`review.py`（`ReviewStore`：应用自己写的笔记等每周回顾，`review.json`）、`learn.py`（`Learner`：从用户的保留 / 丢弃学习的朴素贝叶斯，`learned.json`）、`proposals.py`（旧的逐条建议，只剩迁移用）、`curator.py`（`Curator`：每轮结束后问引擎一次，把握够大的直接写成笔记，限频）；**这个包要保持轻量，子进程要 import 它**；细节见「共享记忆」「自动记笔记，每周回顾一次」两条和 `docs/handoff.md` 里「2026-11-06 共享记忆的自动更新…」那条批次记录 |
| `core/extension/{local_sources,manifest,skills,mcp,mcp_host,session_hooks}.py` | 发现本地来源、解析技能和插件清单，不因预览而信任命令。每个执行会话的 MCP 宿主管理握手、声明缓存、重启和回收；会话 Hook 的启动上下文只在首个已采纳的提示后消费。`desktop/setting/extension_panel.py` 接桌面的规则和插件设置命令。 |
| `core/extension/hooks.py`、`core/prompt/context_envelope.py`、`core/memory/recall.py` | 应用自己的 hook 层（各引擎共用，目前只有「发送前」一处：`Hooks.prompt`）、加在用户文字后面的 `<wittycode-context>` 块（`wrap` / `strip`）、判断哪些笔记和这条消息有关（纯函数）；见「共享记忆」一条的 (f) (f2) |
| `core/session/{record/store,record/indexed,archive/page_ranges}.py`、`desktop/ui/{page/cache,history/projection,page/turn_window,page/turn_delta}.py` | 正式会话 JSON 保留完整历史；Session 按索引返回原始记录，桌面投影生成页面 ID、附件和增量。显示缓存另有带版本的 UTF-8 字节索引。主对话和专家详情只先展示最近 5 轮，上翻再取一页并保留阅读位置。加载过的旧轮不影响模型上下文；实时只传变化回合里的字段和新增文本。历史打开统一只读本地页：不因旧页面未声明分页而连接后端、恢复工单或读完整正文。需要准备的旧存档由用户显式操作。`desktop/ui/page/display_cache.py` 管首屏索引、逐会话快照队列和关闭时落盘；重开等待该行最后一次写入，不连接引擎。实时会话由 `desktop/ui/page/turn_projection.py` 统一生成窗口和增量，差异只对照页面已收到的版本，不对照后台生成的显示缓存。`Cache(None)` 不缓存（测试） |
| `desktop/core/files.py` | 对话里的文件链接：`parse_ref`（`path:行[-止行][:列]`，盘符的冒号不当行号）、`resolve(原文, 项目)`（相对路径按会话的项目文件夹、`~`、`file:` 地址；找不到 / 是文件夹 / 在别处的错误都是 `FileProblem`，一句中文）、`is_runnable`（`.exe .bat .ps1 .py .js` 这类程序和脚本）、`read_for_panel`（≤ 1.5 MB、识别 UTF-8 / BOM / UTF-16 / GB18030、二进制拒绝）、`preview_kind / preview_size / image_data_url / office_data_url`（PDF、图片和 Office 文件不读文本：PDF 由页面逐页要，图片和 Word／Excel／PowerPoint 的原始字节经 `files.page` 以 `data:` 交给页面，Office 包先核对大小、ZIP 结构、条目数、解压总量和每个条目的真实长度与 CRC；见「侧栏预览 PDF 和图片」「侧栏预览 Word／Excel／PowerPoint」两条）；细节见「对话里的文件链接」一条 |
| `desktop/core/speed.py` | 状态栏的 TPS：一轮的输出 token ÷ 模型用时，`speed_of(turns)` 取最近一轮能测的；计时在 `transcript.py`（`Turn.blocked_seconds` / `first_output_at` / `model_seconds` / `output_tokens`）；细节见「TPS」一条 |
| `core/session/meter/token_count.py` | `Tokens` 统一单次用量的值类型；`UsageLedger` 持有整个会话的总和及各绑定的计数基线；`TurnMeter` 记每轮用量。 |
| `core/provider/api/`、`desktop/setting/provider_panel.py` | API Provider 独立维护当前资料目录的 `models.json` 和分组别名，解析配置草稿、绑定凭据，按需请求模型清单。窗口只看脱敏配置，修改成功后再刷新模型菜单；查询模型不保存草稿。 |
| `core/session/{turn/record,view/transcript}.py`、`desktop/ui/page/viewmodel.py` | 引擎的中立事件归约成轮 / 块 / 活动组（transcript）；视图模型转页面要的 JSON（viewmodel） |
| `desktop/setting/profile.py`、`core/config.toml` | 前者存用户偏好和设置文件路径；后者随应用交付，由 `core/limits.py` 加载执行边界。核心由装配层注入数据路径和偏好值，不查桌面的设置文件。 |
| `core/prompt/attachment.py` | 用户显式上传：Pillow 校验、转换和压缩图片，pypdf 提取 PDF 文本，统一处理路径与字节。不负责文件预览，不授予模型工具访问权。 |
| `core/prompt/{handoff,interaction}.py`、`core/tool/{diffs,description}.py`、`desktop/core/catalog.py`、`desktop/ui/page/{toolinfo,timefmt}.py` | 换引擎的文字交接、模型目录、上下文用量、diff、工具摘要、审批 / 提问、思考用中文、时间格式、CREATE_NO_WINDOW |
| `dev-tool/` | 工程配套，产品不导入：`samples.py`（测试用样例文件） |
| `desktop/ui_dist/` | 构建产物（`index.html` 单文件），不进 git |
| `tests/`、`fixtures/` | 按模块分的单元 / 集成测试 + `test_app_e2e.py` 整机测试（`electron_support.py` 的 `Rig` 用 Chromium 输入事件驱动真页面）；`app_support.make_core` 是真的自有循环接本机假 Responses 服务（`fake_responses.py`），`fake_devin.py` 是假的 `devin acp`；`conftest.py` 让每个测试的设置目录指向临时目录 |
| `evals/` | Harness 评测集（不进发布包）：`taskset.py`（任务的定义、任务文件夹、判定、不用模型的 `verify`）、`runner.py`（把任务交给真的 `ChatGPTEngine`、控制器和循环；`Pilot` 代替用户批准、拒绝越界读写、按 Token 和时间叫停；整轮预算）、`metrics.py`（从会话的请求诊断和回合里读出请求数、四类 token、折算成本、分项用时、前缀打断）、`report.py`（结果表和两次运行的对比）、`__main__.py`（`python -m evals list / verify / run / compare`）、`tasks/`（`exercism/` 8 道公开题，MIT，来源和哈希在 `SOURCE.json`；`probes/` 5 道针对 Harness 行为的自编题；`suites.json`）；见「Harness 评测集」一条 |

## 发布包

- 图标（2026-11-14）：入口 EXE 和包内 GUI 宿主 `python/pythonw.exe` 都使用 `desktop/asset/icon.ico`；根目录另附 `WittyCode.ico`，可供快捷方式使用。构建仅修改 GUI 宿主的图标资源，不修改系统 Python，修改说明随 `THIRD_PARTY_NOTICES.txt` 一起发布。

- Windows 发布候选：`WittyCode.exe` 是 Electron 宿主，主进程和 preload 在 `resources/app/`；内嵌 Python 和服务代码分别在 `python/`、`app/`。`site-packages/` 不打包 Qt。外层单文件安装器校验 ZIP 后释放到 `%LOCALAPPDATA%/WittyCode/electron/app-<版本>/`，在安装阶段切换用户数据布局和补齐默认专家；旧版目录不会被安装器清理。安装器自检和内嵌服务集成冒烟不代替安装后 G9。

## 仓库与许可证

下面是原 `AGENTS.md`「版本控制」一节的原文；其中的规则以 `AGENTS.md` 为准。

- 仓库就是工程根目录（`git init` 已做，分支 `main`，远端 `origin` = `git@github.com:WittyRyuji/WittyCode.git`，**公开仓库**；2026-11-11 第一次推送（普通合并了远端只含 `LICENSE` 的 `Initial commit`），当晚用户要求清掉历史里的旧截图和旧名字，最后用户删库重建，历史是一个根提交（见「包改名 `desktop/`…」一条的 (e)）。以后推送仍然只在用户说推的时候做，且要先在同一条命令里重设 `GIT_SSH_COMMAND`（见「斜杠菜单去掉 `/new`…」一条的 (d)））。每个任务结束、测试通过后本地提交一次：标题用英文一行祈使句（如 `Add file links in the conversation`），正文写做了什么和为什么，结尾带 `Co-authored-by: factory-droid[bot] <138933559+factory-droid[bot]@users.noreply.github.com>`。提交前看一遍 `git status` 和暂存的差异，不要把无关文件带进去。
- `.gitignore`：`.venv`、`desktop/frontend/node_modules`、`desktop/frontend/dist`、`desktop/ui_dist/`（生成物，克隆后先 `cd desktop/frontend; npm install; npm run build:app` 才能启动）、日志都不进库；`sandbox/` 是对真实程序做探针的草稿区（Codex CLI 副本约 460 MB、录像、截图），整个忽略，只放行文档里要求跑的脚本（`mutate_*.py`、`e2e_loop.ps1`、`real_window_smoke.py`、`chatgpt_real_probe.py`、`chatgpt_probe_dryrun.py`、`followup_real_probe.py`、`probe_review_links.py`）。新脚本如果文档要求别人跑，要在 `.gitignore` 里加放行。`.gitattributes` 是 `* text=auto`（库里统一 LF；Windows 工作区检出时是 CRLF，提示里的「LF will be replaced by CRLF」不是问题）。
- **仓库是公开的，不要把个人信息写进去**：演示数据和测试里的邮箱用 `demo@example.com`、用户名用 `me`（`C:\Users\me\…`）；真实路径、令牌、会话内容不要进测试和录像。已经替换过一次（2026-11-06）。
- **公开仓库里不许出现的东西（2026-11-11，用户：「仓库文档里面要清理干净我本地的信息、授权等等私人信息」）**：(1) **本机信息**：真实的绝对路径（开发目录、`CODEX_HOME` 的真实目录、`C:\Users\<真名>\…`）、本机文件夹名、机器名、「这台机器有 / 没有什么」的叙述（写「测试时没有」，不写「这台机器没有」）、用户设置里的具体数值；(2) **授权与身份**：令牌、密钥、SSH 密钥的文件名、git 邮箱、机器上有哪些令牌环境变量（连变量名都不写）、账号邮箱、套餐等级（`Pro` / `Plus`）、会话 / 账号 id；(3) **用户的其他项目、私有仓库、个人技能名和个人学习内容**：演示数据和测试里一律用中性名字（项目 `wittycode`、`inventory-api`，技能 `weekly-report`，路径 `C:\Users\me\…`）；(4) 这些同样不许出现在截图、`fixtures/` 的录像、测试数据、代码注释、提交说明和文档里。文档里需要路径时写 `<项目根>`、`%CODEX_HOME%`、`<私钥路径>` 这类占位。**进库前自查**：用 `git grep` 查用户的其他项目名、Windows 用户名、本机开发目录的路径、邮箱、`id_rsa`、`TOKEN`；截图要看一遍；新录的 `fixtures/` 先把 `cwd` 和路径换掉（含被流式输出拆成几段的路径）。2026-11-11 全库清过一遍：文档里的本机路径和 Codex 数据目录、SSH 密钥名、git 邮箱、令牌环境变量名、套餐等级、Codex 沙盒密钥路径、另一个本地项目和私有仓库的叙述、另一个同类客户端的名字、个人技能名，`fixtures/` 里 45 个文件的 `cwd`，`sandbox/` 探针里写死的开发目录。剩下的旧产品名 `droid-desk`（设置迁移和历史叙述）、公开的 GitHub 用户名和测试里的假数据是有意留的。
- **许可证（2026-11-11）**：Apache-2.0，版权人 `NiuXiao@WittyLoong Studio`（用户给的名字，原样写）。`LICENSE` 是 apache.org 的原文（构建时逐字核对过，不要改）；`NOTICE` 写版权行、DS Harness 的想法来源（MIT，没用它的代码）和第三方说明；`pyproject.toml` 有 `license` / `authors`；README 末尾有「许可证」一节。Electron 发布候选随包带 `LICENSE.electron.txt`、`LICENSES.chromium.html`、`THIRD_PARTY_NOTICES.txt` 和 `licenses/`。源码与安装候选均不依赖 Qt。`.gitignore` 还忽略 `dist/`、`build/`、`.venv-build/`（发布构建的产物和打包用的虚拟环境）和 `outputs/`（交给用户的报告和导出，不属于项目）。
