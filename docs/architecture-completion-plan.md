# 架构迁移收尾：完整修复计划与验证方案（第八版）

基线：`dev · 33782ea`（`core/` 代码与 `5a5c5dc` 相同；期间 `306345f` 移除新建会话的独立 Goal 按钮，`c6b1f99` 新增 `dev-tool/architecture/`），2026-12-10。本文是实施计划，不是实施记录。第三版新增：Antigravity 后端（§1 第 10 条、§3.6、P7）、Factory 引导（§1 第 11 条、P8）、后端注册表（§3.7、P9）、Observer 接入、异常退出的证据对账与预算续派（§5.9–§5.11 的 F8、F10、F11）。它取代前七版，并整合下面三份材料：`docs/wittyharness-fusion-impact-assessment.md`（身份与错误契约）、`docs/provider-fusion-layout-assessment.md`（分层与逐文件分析），以及一份不进库的独立审查。三份材料里的事实仍然有效；凡与本文冲突，以本文为准。

第四版补充与修正：（1）Grok 订阅迁移到 Grok Build SDK 的官方授权路线（P10、§3.8），对话正文默认识别本地文件路径且不覆盖原有链接（U1、§5.12），以及专家龙头像偶发空白的合成像素排查与验收（U2、V6）；（2）取证席（`get_detail`）的结构化协议、同次步数内纠错、单项与整轮未决判定，以及“已核实无匹配／不存在”回执（F6）；（3）Fusion 权限透传：修复 `full` 下 Main 无法 `git push`、专家与 `~runner` 的 shell 被锁成只读、`ask` 档清空写授权、原生 ACP 席位权限脱节（F12、§5.13、V11）；（4）L2 席位按身份亲和绑定与专属锁定（F13、§5.14），不改动 AA Index 效用公式与 L1–L3 分档曲线；（5）合入对照 `dev@33782ea` 源码逐行核实的全部 9 项审查修正（`Policy` 旧版回读兼容哨兵与 V8 只读／续写拆分、V10 分别执行 `--part all` 与 `--part windows`、F10 观察证据／恢复账本写入边界与 `resume.py` 在途 `409` 条件、F8 `4 fact + 1 judgement` 与既有 `U08` 映射、F11 保留 `authorize.verify` 完整校验与 `prepare_order.py` 分支现状、目标路径静态导入投影与当前源码区分及 `target.py` 待同步旧描述、本地化不完整现状与 `sources.py` 三类语义区分、`build_release.py` 排除规则与 `JobStore` 全量 11 张表对称、§10 Factory 引导准确主语）。

第五版修正（2026-12-10，按用户对审阅意见的逐条裁定）：（1）F12：在实现操作系统沙箱之前，权限完整透传、集成 Main 的权限，不设 task 写入围栏；删去“越界写在生效前受阻”的要求与验收；子专家的 `proceed_always` 不上浮；更正“中途切档不同步”的诊断（专家裁决本来就实时读取 Main 档位，唯一快照在 `prepare_order.py:161–162`）；`ask` 档审批等待不计入单轮时间（§5.13）。（2）F6：问题根源是 Get Detail 失败，修好取证即可，原有讨论意图链路不变（删去原来对讨论态完成门禁的改动）；取证支持有范围的整目录递归查询，边界见 §5.15。（3）阶段：`core/harness/side_stream.py` 提前到第 2 阶段从 `summary.py` 拆出，F6 经它发请求并使用第 1 阶段的错误契约。（4）F13：新增 Researcher 内置身份并独立映射 `research` 工作类型；亲和取值来自专家目录（5 个内置身份加用户新增的身份）；QS 选席按“L2 内先异厂商、再亲和；全同厂商且无亲和时按质量滑条转 L1／L3、异厂商优先”的顺序；F13 单独成第 5b 阶段。（5）F8：Observer 身份与观测代码分开命名，观测代码的目标路径改为 `core/fusion/budget/watch.py`。（6）新增 §8.1 工单库（SQLite）的结构版本与迁移设计。（7）F2 顺带改 `dragonIdentity`；V8 增加 0.4.0 回存丢失身份亲和与工单库跨版本的核对；`target.py` 登记第四、五版新增文件；§11 补齐工作量估算。

第六版修正（2026-12-10，整合用户提供的《补充修正说明：拆除 `5a5c5dc` 过度防御圈与权限传递收口》，冲突处按用户当日再次确认）：（1）新增文首“设计红线”。（2）新增 F14（§5.16）：讨论态不再因未取证被标 `unverified`，`get_detail` 与 `plan_init(preview=true)` 改为按需，`source {path, line}` 改为可选参考，引文改动不再整批作废；它取代第五版“讨论链路不变”的写法，并消除“一个问题两次未决后本轮不能提交计划”的死锁。（3）新增 F15（§5.17）：交付回执按派发前后的文件指纹签发，不再只认 `create_file`／`edit_file`。（4）F12 按补充说明补齐检查席与审批细节；补充说明中的两项经用户确认不采纳：子专家的 `proceed_always` 不上浮，沙箱接入之前不设硬写入边界；“切档要同步子会话档位”经核实不需要。（5）§1 第 12 条记下仓库里未接入的 OS 沙箱原型 `desktop/sandbox/` 及接入前提。（6）按补充说明的落地顺序，第 2 阶段改为“自举修复”：F1–F7、F14、F15 与 F12 的 Main／自有循环部分先做，原生 ACP 席位部分留在第 5 阶段；工单库按阶段分版本（§8.1）。（7）§11 重估为 60–90 工程日。

第七版修正（2026-12-10，按用户对第六版的回答）：（1）F14：`plan_init` 在 Complex 下是硬要求，不是按需能力；按需的只有 `get_detail` 与 `preview`。（2）计划阶段的 `source {path, line}` 与行号要求整体删除，不再保留为可选参考；`verified_sources` 与提交前的引文复查（`before_plan`）一并删除。（3）F12：沙箱先不接（接入是大工程）；现在放行全部围栏，只按工具级询问，`full` 下给所有权限；原生 ACP 席位的原生工具也按 Main 档位放行，不再只放行私有工具桥；Simple 计划下 Main 的直接编辑不再受计划文件清单限制。（4）测试：锁定围栏或拒绝路径的测试直接删除，不改写，也不新增这类测试（§6）；第六版计划新增的死锁回归等用例撤销。（5）§8.1 删除“版本号更高的库不写入”的保护：各版只做加法，旧代码本来就能写新库。（6）§11 第 2 阶段降为 8–13 工程日，合计 59–89。

第八版修正（2026-12-10，按用户对第七版的回答）：（1）F14：`files`、`relations`、`acceptance` 与复杂度公式这条计算链是拆不拆任务的依据，保留；依赖与关联的计算不需要行号，`relations` 由主机从已有文件开头的 import 区粗略读出，再并入 Main 的声明（§5.16）。公式本计划不改，实测后再调整。（2）Simple 计划下 Main 用编辑工具改文件前也要先 `plan_init`（用户确认）；复杂度算出来决定拆不拆任务。（3）新增 F17（§5.19）：身份的工具在设置里用下拉框勾选，另有 All 选项可用任意工具；删除工作类型对工具的上限。（4）新增 F16（§5.18）：原生受控席（Factory、Devin，以及待接入的 Antigravity）每轮重发整份指令（含全局与项目 `AGENTS.md`）、MCP 规则和工具索引，Factory 受控席还每轮新起进程、重放全部历史；改为只在会话首轮或有变化时下发。（5）P8 补上 Fusion 受控原生席位的引导：现在受控席里没有代码取引导。（6）§11 重估为 64–96 工程日。

2026-12-17 用户裁定（收尾执行中）：（1）P10：去掉迁移到 Grok Build SDK 的方案（公开 SDK 只有 Agent 接口，没有自有循环可用的独立推理），继续用已授权的设备码 OAuth 登录，走 Grok 订阅额度和 WittyHarness／Fusion 自有循环；§3.8、P10、V2、V9 相应改写。（2）F12／V11：越界写只记录编辑工具写到 task `paths` 之外的文件；shell、脚本和子进程的写入在 Windows 上无法可靠归属到专家，只作为未归属观察（`shell_changes`）列出，不要求归属。（3）V5：原个案的问题（L1 检查记录 `role=main` 写得进、读不出）已修复，合成个案在内存只读恢复、安装版只读打开均通过，按通过判定，不再要求原个案副本。（4）V9：A 组改为 Main、L2、L3 全用 DeepSeek Flash，B–E 按原矩阵；无用量回执的请求一律按豁免处理、预留照计并继续，逐笔列入报告。（5）Antigravity 引导：官方 ACP 文档写明回合中途发送 prompt 会引导当前回合，用户认定可以引导，须真实回合查证后再打开；本机网络出口被 Google 拒绝（地区不支持），用户定暂缓。

2026-12-19（收尾执行中）：（1）Antigravity 引导：网络恢复后在真实回合查证通过，已按官方文档打开（`Source.steer_documented`）：运行中再发的 prompt 并入当前回合，先发的 prompt 立即以 `end_turn` 应答且不带用量，停止原因和整回合用量在后一个应答上；据此修正了“后一个应答才是 `cancelled`”时回合记成完成的问题，P8 验收通过。（2）用户豁免 Devin 的真实模型测试：V9 的 C、D、E 组和 Devin 普通回合不在新候选上重测，沿用上一候选（`1994c453`）的实发结果；B 组的候选池去掉 Devin 后重测。不再追查 Devin 回报的模型显示与所选档位不一致。

**目标结构的唯一来源**是 `dev-tool/architecture/target.py`（迁移清单）。`dev-tool/architecture/build.py` 把它和当前代码一起渲染成审阅页 `outputs/architecture/target-architecture/WittyCode_Target_Architecture.html`，页面有目录、文件、每个文件的调用、功能分类、需改写的调用和平铺对比几个视图。重建命令：`.\.venv\Scripts\python.exe dev-tool\architecture\build.py`。后面的残留检查、分层检查和设计 HTML 都从同一份清单读取。

**交付方式：** 一次完整交付。内部按 §7 的依赖顺序分批提交，每批都保持全量测试为绿；最后在同一个安装版 exe 候选上完成 §9 的全部验证才算结项。

**设计红线（补充说明 §一，本计划各项不得改动其核心逻辑与公式）：**
1. 核心底座与工具分派：`core/session/`（追加式归档、检查点、事件日志、按需召回）与 `core/harness/`（自有循环、`ToolDispatcher`、并发只读、`ShellWatch`）。F12 只改 `toolset.py` 的权限分支。
2. Fusion V1.2 工单骨干与选席体系：SQLite `JobStore` 账本（§8.1 只做加法）、Drive 证据存储、`router.py` 光滑阈值曲线、`model_selection.py` 效用公式 $U = x \cdot \text{score}/5 - (1-x) \cdot \text{cost}/5$、`review_seat.py` 异构厂商盲审与作者不自审（F13 只在其上加身份亲和）。
3. `plan_init` 的复杂度判定与依赖图：`core/fusion/plan_complexity.py:82–110` 用 `files`、`relations`、`acceptance` 计算 $H = N^{\log_2(1+|\text{relations}|)} + |\text{acceptance}|$ 与阈值 $T = 6 - 3q^2(3-2q)$，`complex = H >= T` 决定是否走工单；`core/fusion/plan_graph.py` 按产出／消费契约推导任务依赖、检测循环依赖、禁止并行写重叠。F14 只删除计划阶段的 `source`／行号要求，以及取证、preview 的前置门禁；`files`、`relations`、`acceptance` 这条计算链是拆不拆任务的依据，保留。本计划不改公式，实测后再按用户决定调整。

## 1. 已确认的事实

1. **原会话的根因（只读核对）。** 存档的 Fusion 账本里有 31 条专家记录，其中 6 条是 L1 检查工单（`role="main"`、`seat="L1"`、`stage="work_order"`；4 条 done、2 条 failed），模型就是 Main 的 Plan 模型。当前代码的 `FusionRegistry.from_json` 拒绝这 6 条记录；只在内存里去掉它们，`from_json` 和 `restore_registry` 都能通过。所以和“主模型不一致”无关，`_retain_task` 丢 `enabled=False` 也不是这次的原因（那个缺陷照样要修）。核对前后，存档的 SHA-256 和修改时间都没变。
2. **Factory 的接入方式。** 现在 WittyCode 用 `droid exec --input-format stream-jsonrpc --output-format stream-jsonrpc` 和 Droid CLI 自己的 JSON-RPC 协议通信，协议版本钉在 `1.221.0`，官方参考已到 `1.406.0`；没有用 SDK。Droid CLI 官方也支持 ACP（`droid exec --output-format acp`，JetBrains、Zed 都用这种方式）。**已决定：Factory 改走 ACP。**
3. **没有应用级本地错误日志。** Python 服务默认把 WARNING 及以上写到 stderr（调试启动改用 DEBUG），Electron 默认不保留该输出；没有写到文件的应用级错误日志处理器。
4. **界面本地化不完整。** 本地化机制已经有：`desktop/localization/<语种>.md` 词表，Python 和前端（`desktop/frontend/src/lib/locale.ts`）读同一份，部分组件（如 `desktop/frontend/src/lib/format.ts:58–62` 的六个工单状态标签）已在用 `t(...)` 渲染。但 `zh-CN.md` 当前共 24 行（含注释与空行），只覆盖少量键值；前端 91 个文件里约 1480 行写死了中文，Python 184 个文件里约 1400 行非注释中文，其中大量是用户可见的文案。这是功能缺陷。
5. **本地测试入口**是 `scripts/check_ci.py`（与 CI 对齐：前端构建与检查、ruff、Python 全量、`--part windows` 整机），发布预检是 `scripts/smoke_release.py`。目前没有任何检查覆盖分层、残留、命名合规和持久化读写对称，也没有“需求到用例”的用例库。
6. **打包。** `scripts/build_release.py:166–180` 按显式排除规则把 `desktop`、`workspace`、`core`、`config` 复制进安装包（排除 `desktop/frontend`、`desktop/__main__.py` 及 `desktop/ui` 中非 `HOST_PYTHON` 文件，并将 `desktop/asset/sound` 单列到启动器同级），并非四棵树原样复制；新版本装进新的 `app-<版本>` 目录。持久化数据里不存 Python 模块路径，移动文件本身不改变模块路径引用，但旧存档是否兼容须由 §8 的读写对称与跨版本测试证明，不能由目录复制策略推断。已发现一处现成的残留：`core/fusion/factory_guard.py` 写死了旧模块路径 `desktop.core.fusion.acp_server`。
7. **平铺不只发生在 Fusion。** 按目录直接包含的源文件数：`core/fusion` 85、`core/session` 71、`desktop/ui` 58（其中 Electron 宿主的 TS 文件和 Python 服务文件混在一起）。
8. **两个只有测试在引用的模块**（详见 §5.9、§5.10）：`checkpoint_evidence.py` 在生产路径里没有替代实现；`observer.py` 定义的 4 类 `fact`（超时、按工具调用次数计的超额、越界写、重复调用）与 1 类选配 `judgement`（卡住）里，前 3 类 `fact` 目前由执行层按真实步数、时间和写入路径拦截（其中越界写的拦截在 F12 后取消，见 §5.13），剩下 `repeat` 与 `stuck` 两类没有生产替代。两者都是写好了、但没有接进生产的功能。另有同名的 Observer 内置身份 `config/agents/professors/observer.md`，它是身份说明，不是这段代码（§5.10）。
9. **说明文档已过期。** `docs/project.md` 有 10 处路径已不存在，`docs/knowledge.md` 30 处，`docs/newgate-architecture-check.md` 11 处。
10. **Antigravity 的接入方式。** [Google 官方 ACP 指南](https://antigravity.google/docs/ide/extensions/acp/)记载：`agy acp` 通过 stdio JSON-RPC 提供服务，支持新建、加载、恢复、列出和关闭会话；未登录返回 `-32000 Authentication required`，可用 `agy acp --login`，也支持 `GEMINI_API_KEY`。Gemini 对所有 ACP 客户端可用，第三方模型只向指南列出的客户端开放，WittyCode 不在该名单内。[官方条款](https://antigravity.google/terms/)允许未修改的 Antigravity 运行时通过受支持的接口对接第三方客户端、工具或子代理，也允许 CLI 无头运行；不允许把凭据拿到运行时之外使用、绕过运行时、用它代理裸推理或汇集个人额度。**已决定：Antigravity 经 ACP 接入，作为第 6 个后端，目录 `core/provider/antigravity/`，协议复用 `acp/`。** 这条接入方案尚未用 WittyCode 实机验证。
11. **Factory 的现有适配会拒绝引导。** `core/provider/factory_session.py:560` 的 `steer()` 无论什么情况都返回拒绝（“Factory CLI 的当前适配暂不确认引导回显，请使用排队。”）。这段代码随 newgate 合入（`0a81d6e`），没有对应的测试。这不是 CLI 不具备引导能力的证据；协议参考与握手记录如下：
    - [Factory 的 stream-jsonrpc 1.406.0 协议参考](https://docs.factory.com/droid-exec/stream-jsonrpc-reference.md)列出 `droid.add_user_message` 的 `queuePlacement: "end_of_loop"`，以及 `queued_messages_changed`、`queued_message_handed_back`、`queued_messages_discarded` 三个对账通知。仓库钉的 1.221.0 没用到这些。
    - 上一次 ACP 握手记录中，Droid CLI 1.21.1 的 `initialize` 声明了 `_meta.factory.promptWhileRunning`、`messageRetraction`、`modelsList`，以及 `sessionCapabilities` 的 list、resume、close、fork。该记录只覆盖握手，没有建会话或调用模型。
    - Devin 声明的是 `cognition.ai/midTurnPrompts`，现有假端测试覆盖同一回合的引导；上面的 Antigravity 官方指南明确写明回合中途发送 prompt 会引导当前回合。
    - 结论：三者都有 ACP 引导的文档或能力声明依据；Factory 和 Antigravity 在 WittyCode 中的端到端行为待相应验收。另有两处显示问题：引导失败的提示里出现「。。」；后端不支持引导时，输入框仍提示「Ctrl+Enter 引导」。
12. **没有接入的操作系统沙箱。** 当前执行路径没有沙箱：`core/tool/shell.py:35`、`core/harness/permissions.py:14`、`core/fusion/acp.py:12` 都写明权限检查只看解析后的路径，不约束命令自己打开的路径。仓库里另有一版独立的沙箱原型 `desktop/sandbox/`（`3845339`；Windows 用 Microsoft MXC `processcontainer`，Linux 用 bubblewrap，macOS 用 Seatbelt），没有接入主程序或代理流程（`desktop/sandbox/README.md`）。它与 F12 相关的现状：本机 `python -m desktop.sandbox --probe` 报告不可用（MXC 依赖 Node ≥ 24 与 `@microsoft/mxc-sdk` 未安装，应用也不负责安装）；公共 API 只能把整个工作区设为可写或只读（`desktop/sandbox/core.py:237–265`），MXC 层本身接受多条可写路径（`desktop/sandbox/windows.py:223–225`）；网络固定关闭，`git push` 等需要网络的命令不能在里面跑；base-container 里 `powershell` 与 `node` 启动即 `STATUS_DLL_INIT_FAILED`（`desktop/sandbox/WINDOWS.md` 已知限制），而 shell 工具跑的正是 Windows PowerShell 5.1（`core/tool/shell.py:98–125`）。用户已定：沙箱先不接（接入是大工程）；现在放行全部围栏，只按工具级询问，`full` 下给所有权限（§5.13）。

## 2. 设计 HTML 的缺陷

`outputs/architecture/fusion-task-v1-design/` 的设计稿有七处缺陷：
1. Fusion 的 55 个路径除 `drive/` 外全部平铺，没有分组；
2. 把后端传输放进 Fusion（`acp.py`、`acp_server.py`、`factory_seat.py`），导致 Devin、Factory 各有两套会话实现，还出现了跨包访问私有属性；
3. 把通用能力放进 Fusion（`title.py`、`summary.py`、`backends.py`）；
4. 没有 provider 标准，Factory、Grok 因此散在顶层，各后端同一职责的命名各不相同；
5. 没有错误契约和日志要求；
6. 没有持久化读写对称的约束，L1 检查记录写得进、读不出就是这样产生的；
7. 内容过期：列出的 5 个文件早已不存在，新增的大量文件没有覆盖。

修正方式：设计稿改为从 `dev-tool/architecture/target.py` 生成目录与文件部分，协议部分（工单 V1.2）保持不变；第 9 阶段重建并核对。

## 3. 目标架构

### 3.1 分层规则（写成自动检查，进入本地与 CI 测试）

- **L1**：`core/fusion` 只经 `core/provider` 的中立契约（`contracts`、`model`、`inference`、`errors`、`sources`、`discovery`）使用 provider。
- **L2**：`core/session` 和 `desktop` 只经 `core/fusion/__init__.py` 和 `core/fusion/errors.py` 使用 Fusion。
- **L3**：后端包（`chatgpt`、`api`、`grok`、`devin`、`factory`、`antigravity`）之间互不 import。
- **L4**：协议包（`common`、`acp`）不 import 后端包；后端差异通过配置注入。
- **L5**：文件级没有循环 import；Fusion 与 Session 之间、Fusion 与 Provider 之间没有包级双向依赖。同一系统内子包之间的双向依赖由审阅页列出，迁移时尽量减少，但不作为硬性门槛。
- **L6**：不跨包访问私有属性。
- **L7**：`core` 不 import `desktop`。

审阅页的“调用与规则”视图，列出了架构生成器（`dev-tool/architecture/build.py:45–57, 79–127, 172–175`）在指定静态导入扫描范围内（工作树受跟踪的 Python 文件与 `desktop/ui/*.ts`，明确排除 `desktop/frontend/` 与 `desktop/asset/`）将输入快照投影到目标结构后仍违反规则的导入关系：L1 共 7 处，L2 34 处，L3 2 处，L4 6 处，指向被删文件的 1 处。该数字是该工作树快照的静态导入关系投影，不是全仓运行时调用总数；它们对应迁移中必须改写的导入与调用。扫描范围只含 `core`、`desktop`、`workspace`，残留检查另须覆盖 `tests/`、`evals/`、`sandbox/`、`scripts/` 和 `dev-tool/`（§7）。

### 3.2 core/provider

```text
core/provider/
  contracts.py  model.py  inference.py  errors.py  sources.py  discovery.py   中立契约
  common/    http.py  sse.py  route.py  responses.py  anthropic_messages.py
             chat_completions.py  bedrock_converse.py  aws_sigv4.py         多个后端共用的协议件
  acp/       jsonrpc.py  ordered.py  connection.py  session.py  turn.py  events.py  items.py
             interaction.py  history.py  options.py  values.py  side.py  guarded.py  errors.py
                                                                             ACP 协议（Devin、Factory、Antigravity 共用）
  chatgpt/   account.py  auth.py  jwt.py  models.py  transport.py  errors.py   GPT Plan（自有循环）
  api/       account.py  models.py  transport.py  errors.py  keys.py  environment.py  discovery.py  draft.py
                                                                             API Key（含 OpenAI Key 的 Responses 路线）
  grok/      account.py  auth.py  models.py  transport.py  errors.py         Grok 订阅（§3.8，WittyHarness 自有循环）
  devin/     locate.py  account.py  models.py  engine.py  session.py  policy.py  guarded.py
                                                                             Devin 专用薄兼容（经 acp/）
  factory/   locate.py  account.py  models.py  engine.py  session.py  policy.py  guarded.py  index.py
                                                                             Factory 专用薄兼容（经 acp/）
  antigravity/  locate.py  account.py  models.py  engine.py  session.py  policy.py  guarded.py
                                                                             Antigravity 专用薄兼容（经 acp/）
```

- 不单独设 `rpc/`：Factory 改走 ACP 后，stdio JSON-RPC 底座只有 ACP 在用，所以 `jsonrpc.py`、`ordered_rpc.py` 并入 `acp/`；`process_errors.py` 并入 `acp/errors.py`（`ACPError`）。
- `acp/` 只放协议本身。现在的 `acp/` 其实就是 Devin 后端，账号、发现、模型、引擎、权限档这些 Devin 特有部分都移到 `devin/`。现在协议代码反向依赖 Devin 的 6 处（L4）改成由 `devin/`、`factory/`、`antigravity/` 注入配置。
- Fusion 的受控原生执行（原 `fusion/acp.py`）改成通用的 `acp/guarded.py`，Devin、Factory、Antigravity 各用自己的 `guarded.py` 提供配置；不再访问 `engine._client_factory`。受控席的指令、MCP 规则与工具索引只在会话首轮或有变化时下发（F16，§5.18），回合中途的引导也在这里接上（P8）。
- Antigravity 的薄兼容只放它和其他 ACP 后端的差异，见 §3.6。合规约束（§1 第 10 条）是这个后端的实现要求，写进代码评审和检查。
- 引导（回合中途发消息）由 `acp/turn.py` 统一实现：回合进行中再发一个 `session/prompt`，并入当前回合。是否打开由各后端的 `<Backend>SessionProfile` 按 `initialize` 的声明判断（Antigravity 不声明，按官方文档打开），不再按后端写死（P8）。
- Factory 现有的 `FactoryClient`、`factory_history.py` 删除，`factory_session.py`、`factory_engine.py` 改写成建在 `acp/` 之上的薄配置。`factory/index.py` 是不启动 CLI 就能列出会话的本地索引；ACP 已声明 `sessionCapabilities.list`，第 4 阶段比较两者列出的内容和启动开销后，决定是否删除。
- `protection.py` 移到 `core/protection.py`（插件连接器也在用）；`acp/side_policy.py` 移到 `core/session/side_policy.py`（所有引擎共用）。
- 当前生产代码是 `core/provider/api/backend.py:42, 323–328` 直接导入并调用 `core/provider/grok.py`，而 `grok.py` 依赖 `api/entries.py` 的 `ApiModelSpec`；投影到目标路径后表现为 `api/transport.py` 与 `grok/account.py` 之间的跨后端互相依赖（违反 L3）。迁移时改为经中立的 `ModelInfo` 和 `route` 交换数据。

### 3.3 同职责同名的接口规范

`contracts.py` 定义 Protocol，所有后端跑同一套契约测试（§9 的 V2）。

| 职责 | 文件 | 类名 | 必须提供 | 适用 |
|---|---|---|---|---|
| 账号状态 | `account.py` | `<Backend>Account` | `snapshot()`、`sign_out()`、`add_listener()` | 全部后端 |
| 交互登录 | `auth.py` | `<Backend>SignIn` | `start()`、`cancel()`、`result()` | chatgpt、grok |
| 模型目录 | `models.py` | `<Backend>Models` | `list_models() -> list[ModelInfo]`、`model_info(id)`、`model_window(id)`、`invalidate()` | 全部后端 |
| 推理传输 | `transport.py` | `<Backend>Transport` | `stream(request) -> AsyncIterator[Event]` | chatgpt、api、grok |
| 协议件 | `common/<协议>.py` | 模块函数 | `build_body(request, route)`、`read_stream(source, origin)`、`failure(payload)` | 共享协议件 |
| CLI 发现 | `locate.py` | 模块函数 | `locate(configured) -> Path \| None` | devin、factory、antigravity |
| 原生引擎 | `engine.py` | `<Backend>Engine` | `list_models`、`model_info`、`model_window`、`list_sessions`、`open_new`、`open_saved`、`close_all`、`path_changed` | devin、factory、antigravity（建在 acp/ 上） |
| 会话配置 | `session.py` | `<Backend>SessionProfile` | 模式、权限、模型选项、上下文窗口来源、引导与撤回能力（按 `initialize` 声明） | devin、factory、antigravity |
| 受控执行 | `guarded.py` | `<Backend>GuardedProfile` | 守卫配置、模型确认；执行由 `acp/guarded.py` 的 `AcpGuardedRunner` 完成 | devin、factory、antigravity |
| 权限映射 | `policy.py` | 模块函数 | `levels()`、`to_native(level)` | devin、factory、antigravity |
| 错误 | `errors.py` | 见 §4 | `classify(...) -> WittyError` | 全部后端和协议包 |

现在同一种职责各后端名字都不同（请求组包有 6 种函数名，流解码 4 种，失败映射 5 种，账号和模型目录的类名也各不相同），这次全部统一。

### 3.4 core/fusion

按审阅页“目录”视图分子包：`team/`、`catalog/`、`context/`、`routing/`、`reference/`、`plan/`、`task/`、`check/`、`turn/`、`tool/`、`budget/`、`recovery/`、`discussion/`、`native/`、`drive/`。另外：

- 一级目录只留 `__init__.py`（门面）和 `errors.py`（`WittyFusionError`）；
- 移出 Fusion 的有三个：`title.py` → `core/harness/title.py`，`summary.py` → `core/harness/native_summary.py` 和新的 `core/harness/side_stream.py`（`side_stream` 在第 2 阶段先拆出，见 §7），`backends.py` → `core/provider/sources.py`；
- `native/` 只留 Fusion 自己的部分：`tool_bridge.py`、`guard.py`、`seat.py`；
- 新增 `task/types.py`，用来拆掉 `protocol` 和 `task_*` 之间的循环 import；新增 `task/job_schema.py`（§8.1）、`discussion/detail_query.py`（§5.15）、`routing/affinity.py`（§5.14）；
- 观测代码 `observer.py` 迁到 `budget/watch.py`，与 Observer 身份分开命名（§5.10）。

### 3.5 core/session 与 desktop/ui

- **core/session**（71 → 一级 11 个）：分成 `archive/`、`checkpoint/`、`storage/`、`summary/`、`turn/`、`input/`、`binding/`、`record/`、`meter/`、`view/`、`goal/`、`recall/`。一级目录只留服务、会话、状态、生命周期、计划模式、侧请求、标题这类核心文件。`model_engine.py` 改名为 `harness_engine.py`，因为它是 WittyHarness 自有引擎，不是“ChatGPT Plan 引擎”。
- **desktop/ui**（58 → 一级只留 `__init__.py`）：Electron 宿主的 TS 文件进 `host/`；Python 服务分成 `service/`、`session/`、`history/`、`page/`、`sidebar/`、`media/`、`panel/`。

具体到每个文件的去向，以审阅页和 `target.py` 为准。

### 3.6 Antigravity 接入要点

| 项 | 做法 |
|---|---|
| 启动 | `locate.py` 在 PATH 和官方安装目录里找 `agy`，不递归扫盘；用绝对路径启动 `agy acp`，Windows 下加 `CREATE_NO_WINDOW`；退出时先停消费者，再回收子进程。 |
| 工作目录 | `cwd` 用真实项目根，需要多个目录时加 `--add-dir`。不走 Devin 的空目录桥。 |
| 参数 | 挂 HTTP MCP 时加 `--process-per-session`；是否加 `--sandbox` 由 `policy.py` 按权限档决定；不用 `--dangerously-skip-permissions`。不传 `--log-file`：agy 的日志留在它自己的默认位置，WittyCode 只在自己的错误日志里记 ACP 错误（§4.4）。 |
| 登录 | 未登录时 ACP 返回 `-32000 Authentication required`，转成 `ACPError`（原因码 `acp.auth.required`，401，`backend=antigravity`）。设置面板引导用户自己在终端运行 `agy acp --login`。WittyCode 不读取、不保存、不转发 Antigravity 的凭据；`GEMINI_API_KEY` 只由用户自己的环境提供。 |
| 模型 | 模型和 thinking 档位从 ACP 实际返回的会话配置项读取，不写死名单。WittyCode 不假定提供第三方模型，官方可用范围见 §1 第 10 条。上下文窗口从 ACP 的用量通知或配置项取，第 4 阶段实测。 |
| 引导 | 官方文档写明“回合进行中发送的 prompt 会引导这一回合，不另开新回合”，所以走 `acp/turn.py` 的通用引导。是否打开：Factory 和 Devin 以 `initialize` 的实际声明为准，Antigravity 按官方文档打开（`Source.steer_documented`，P8）。2026-12-17 用户认定按官方文档可以引导，须真实回合查证后打开；2026-12-19 网络恢复后查证：引导并入当前回合，先发的 prompt 立即以 `end_turn` 应答，停止原因和整回合用量在后一个应答上。 |
| 权限 | 保留原生工具。沙箱实现之前不设写入围栏（§5.13）：收到 ACP 许可请求时，`policy.py` 按 Main 当前 `ask / code / full` 档位和 Main 已有的会话授权裁决，需询问时经 `answer_agent_permission` 转发到 Main 界面审批；身份文件的工具上限（如 QualitySampler 没有编辑工具）在许可回调里体现。官方指南说明，Antigravity 自己已允许或拒绝的操作不会再询问，这类操作 WittyCode 不另行拦截，作为已知限制写进设置页说明与 V9 记录。 |
| MCP 与角色 | 会话挂 WittyCode 的 Fusion MCP 和共享记忆 MCP。席位职责和“优先用 WittyCode 工具”的规则随会话首包下发（之后只在变化时补发，F16），不往用户的 Antigravity 配置目录写角色文件。`--agent` 只在能指向 WittyCode 自己目录里的文件时才用，第 4 阶段确认。 |
| Fusion 席位 | Antigravity 的模型进入 L1、L2、L3 和检查席的候选池，由选席逻辑按参考数据与可选的身份亲和（§5.14）挑选，不在代码里给某个席位写死某个模型。检查席按所派身份的工具上限运行，其余权限同 Main。 |
| 合规 | 不在启动参数里传凭据，不由 WittyCode 主动注入凭据；`agy` 可按官方方式使用用户已设置的 `GEMINI_API_KEY`。验证没有读取 Antigravity 的 OAuth 凭据、没有绕过 `agy acp` 直接调用模型、不修改 agy 安装和配置。 |

### 3.7 后端注册表：新增后端只改一处

现在与后端／引擎相关的多份名单分散在各处：`core/session/identity.py` 的 `ROW_PREFIXES`、`desktop/setting/profile.py` 的 `MEMORY_ENGINES`、`core/memory/learn.py` 的 `_ENGINE_NAMES`、`desktop/frontend/src/lib/memory.ts` 和 `lib/models.ts` 里的 `ENGINE_NAMES`、`desktop/frontend/types.ts` 的 `Engine`。这些名单语义并不相同，且维护已脱节（例如 `learn.py:178–179, 195–196` 本身接受任意非空引擎名作为记忆特征，缺少显示映射时回显原值；缺 Factory 显示名不等于记忆功能拒绝 Factory）。生产代码（含前端模拟数据）里有 45 个文件直接写着 `"devin"`。每加一个后端都要排查遍这些地方，漏掉一处就是显示缺失或存档映射错误。

改法：`core/provider/sources.py` 作为唯一的后端元数据注册表，登记活跃后端 id、所属会话运行引擎、模型来源前缀、存档行前缀、显示名的本地化键，以及能力（引导、撤回排队、会话列表）。派生时必须严格区分三种不同语义，不能为了去重而合并它们的含义：（1）**会话运行引擎**（`wittyharness` 自有循环 vs 各原生 ACP 引擎）；（2）**模型来源前缀与存档行前缀**；（3）**记忆作者名与历史导入显示标签**（除活跃后端外，保留 `codex`、`claude` 等外部导入／历史作者显示映射）。Python 侧与活跃后端对应的清单都从 `sources.py` 派生，前端经页面启动数据拿到同一份。`tests/architecture/test_backend_registry.py` 检查注册表以外不再手写活跃后端 id 的重复字面量清单。已有的行前缀 `dv:`、`cg:`、`fy:` 保持不变，Antigravity 新用 `ag:`。

### 3.8 Grok 订阅：沿用已授权的设备码 OAuth（P10）

- **已确认的方案（2026-12-17 改定）。** 去掉迁移到 Grok Build SDK 的方案：公开 SDK 只有 Agent 接口，没有供自有循环使用的独立推理。继续用已授权的设备码 OAuth 登录（`core/provider/grok/auth.py`），模型调用走 **Grok 订阅额度**，可以继续用 **WittyHarness 和 Fusion 自有循环**。登录体验对齐 GPT Plan；会话、上下文、工具执行与权限、Fusion 主代理与专家循环仍由 WittyCode 管理，不交给 Grok Build Agent 或 ACP。
- **落地与兼容。** 将现有 `core/provider/grok.py` 和 `core/provider/api/backend.py` 中的 Grok 订阅接入迁到 `core/provider/grok/`。`auth.py` / `account.py` 管设备码登录、取消、过期／续期和登出；`models.py` / `transport.py` 按中立契约接入模型目录、流式输出、工具调用与回传、取消和用量；登录和套餐错误用 `GrokPlanError`。不读取其他应用的凭据。按订阅授权状态提示登录，保留旧会话和模型来源映射。单独配置的 Grok Console API Key 仍走 `api/`，与订阅授权、用量分开；订阅失败不自动转成按 API Key 计费的请求。`dev-tool/architecture/target.py` 中残留的中间版本旧描述（Grok 写成“设备码登录”、`tool_bridge.py` 漏列 Antigravity）已在第五版同步；F11 收尾上限在清单里已是 600 秒。
- **实现验收。** 假授权端与假传输覆盖授权取消、过期和重登、未订阅、取消推理、工具调用回传、用量与错误归类，以及无外部 Agent 执行工具、不串到 API Key 的回归。V9 在已有 Grok 矩阵内以用户授权的账号实测普通会话与 Fusion 工单，核对用量计入订阅、工具由 WittyHarness 执行、工单由 Fusion 循环收尾。

## 4. 错误体系、错误码与本地日志

### 4.1 命名

| 类 | 用于 |
|---|---|
| `WittyError` | 公共基类（`core/error/base.py`），带 `code`、`reason`、`params`、`detail`、`domain`、`sent` |
| `WittyHarnessError` | 自有循环：Plan / API / Grok 的推理、流、HTTP，自有会话的检查点、锁、归档，循环控制 |
| `GPTPlanError` | ChatGPT Plan 后端专属的登录与套餐错误（`WittyHarnessError` 的子类） |
| `GrokPlanError` | Grok 订阅后端专属的登录与订阅错误（`WittyHarnessError` 的子类） |
| `ACPError` | 外部循环经 ACP 的错误（Devin、Factory、Antigravity），带 `backend` 字段 |
| `WittyFusionError` / `WittyFusionRestoreError` | Fusion 团队、派工、恢复 |
| 其他领域错误 | `ToolError`、`McpError`、`PluginError`、`MemoryRejected`、`ArchiveError`、`AppError` 等保留类名，但都继承 `WittyError` |

`ChatGPTError`、`RequestNotSent`、`AuthError`、`PlanNotEnabled`、`GrokError`、`InferenceError`、`FusionError`、`DevinError`、`EngineError` 等旧类在第 6 阶段全部删除，抛出端和捕获端同批切换。“请求是否已发出”改用 `sent` 字段（`no` / `yes` / `unknown`）表达：没有证据证明未发出，就不按未发出处理。投递状态未知和用量未知是两件事；Fusion 只有在核对用户显式指定的 Token 上限时，才因用量未知阻断该预算内的新请求（§5.11 规则 6）。

### 4.2 错误码定义文件

- 唯一定义在 `core/error/codes.json`：每个原因码（如 `fusion.restore.expert_record`、`harness.checkpoint.write_failed`、`acp.prompt.no_report`）都写明 HTTP 风格的码、本地化键、参数名和英文默认文案。
- `docs/error-codes.md` 由它生成，测试保证两者一致。
- 码的含义参考 HTTP：400 请求无效、401 需要登录、403 被策略拒绝、404 不存在、408 本地等待超时、409 状态冲突、413 过大、422 存档内容无效、423 被占用、429 限流或额度、499 用户取消、500 循环控制内部错误、502 上游异常、503 后端不可用、504 上游超时、507 本地存储失败。

### 4.3 返回结构与多语种

- 返回给界面的结构统一为 `{ErrorCode, ErrorMsg, ErrorDetail}`，例如 `{500, "loop control internal error", "..."}`。
- `core` 只产生原因码和参数，不产生界面文案。`desktop` 在边界上按当前界面语言，用 `desktop/localization/<语种>.md` 里的 `error.<原因码>` 生成 `ErrorMsg`；缺少译文时回退到 `en-US`。测试要求所有原因码在所有语种都有文案。
- `ErrorDetail` 一律脱敏：不含令牌、密钥、凭据，不含供应商原文，不含文件正文和用户消息。页面显示 `ErrorMsg` 和 `ErrorCode`，`ErrorDetail` 可以展开。
- 登录文案只用于真正的登录流程，推理错误码不再去匹配登录文案。

### 4.4 本地错误日志

- **位置：** `%APPDATA%\WittyCode\logs\error.YYYYMMDD.N.log`，`N` 从 0 开始（例如 `error.20261210.0.log`，第二块 `error.20261210.1.log`）。用 `--settings` 打开的隔离窗口，写到各自资料目录下的 `logs\`。
- **轮转与保留：** 单个文件达到 5 MB 就换下一块；保留 7 天；默认只写这一种日志。
- **内容：** 每行一条 JSON：时间、`ErrorCode`、原因码、英文默认文案、脱敏后的 `ErrorDetail`、`domain`、后端、逻辑会话 id、阶段、`sent`、异常类型和脱敏后的调用栈。
- **写入方：** Python 服务和 Electron 主进程都写（后者用 `desktop/ui/host/errorLog.ts`），按行追加并加文件锁。

## 5. 修复清单（全部必做）

1. **F：Fusion 正确性**
   - F1 专家记录读写对称：读写共用同一份席位/角色定义，读取端放行 L1 检查工单的 `role="main"`，包括 retired 的记录。
   - F2 `types.ts` 的 `fusionRole` 补上 `"main"`；`desktop/frontend/src/lib/dragonSprites.ts:117–119` 的 `dragonIdentity` 把 `"main"` 映射到已有的 main 造型（现在非 `light` 一律画成 worker 龙）。
   - F3 `_retain_task` 保留 `enabled=False`。
   - F4 恢复失败（DEAD 状态）后 WittyFusion 标记仍然显示；F5 `_include_linked` 不再把头行硬设为 `fusion=False`。
   - F6 取证席（`get_detail`）失败修复：捕获推理错误；结构化协议与同次步数内纠错；读取边界与 Main 一致；有范围的递归查询；能被主机核对的否定结论。
     - **事实与边界。** `core/fusion/detail_seat.py:24–28, 144–151` 用提示词约定 JSON，且直接绑定 `openai.responses.build_request`／`RequestNotSent`；`:179–182, 212–213` 仅在本地捕获 `(TimeoutError, ValueError, OSError)`（其余供应商异常落到 `detail_dispatch.py:253`），一旦 `json.loads` 因代码围栏或额外说明抛错就直接跳出 8 步循环转为 `unknown`，同次调查不纠错；`:53, :64` 一刀切拒绝所有点开头路径（如 `.github`、`.gitignore`、`.witty_map.md`）和后缀不在列表里的文件；`:47–75` 的搜索只能在指定的单个文件里找，列目录只列一层，所以“项目里没有某实现”这类结论无法核实。`:193`（`if not facts:`）与 `detail_dispatch.py:145–146`（`if not accepted:`）把“经查证确认不存在”的问题也判为 `unknown`；`detail_dispatch.py:145–146` 的“无可用证据”是空回执的后果，不是根因。用户提供的附件记录为两失败一成功，没有原始坏文本，不能认定具体错误字符、目录权限或全部请求失败。
     - **门禁改为按需（F14）。** 第五版曾写“讨论意图原链路不变”；第六版按用户采纳的补充说明改为：讨论态不调 `get_detail` 或诚实报告未决都正常结束，`get_detail` 与 `plan_init(preview=true)` 都是按需能力，`plan_init` 本身在 Complex 下必需，见 §5.16。F6 本身只负责让取证不再失败。
     - **修正（尚未实施）。** （a）经中立侧请求流 `core/harness/side_stream.py`（第 2 阶段先拆出）与统一错误契约捕获推理错误；采用请求层声明、主机可验证的结构化协议，覆盖 §5.15 的查询操作与完成回执的字段及类型，不再仅靠提示词；协议错误在同次调查的步数内反馈纠错，保留历史与已读证据账本，不因单步坏回复清空证据；诊断只保留原因码、解析行列或结构字段位置及仅含结构和占位符的脱敏片段，不含原回复、供应商原文或敏感正文。（b）读取边界与 Main 一致，并支持有范围的递归查询，边界见 §5.15。（c）完成回执区分“已核实有引用事实”、“已核实无匹配／目标不存在（须引用账本里一条完整覆盖的查询记录）”与“未决（`unknown`）”，不强迫否定结论虚构文件行号，也不把未决冒充已核实。
     - **单项与整轮。** `core/fusion/turn_flow.py:62–79` 汇总本轮所有已结问题；分别呈现单项回执与整轮 `ready`／`unresolved`，复用已验证项，不能用一次单项成功掩盖本轮其他未决项，也不能把整轮未就绪说成每项均失败。
     - **未来协议回归（第 2 阶段）。** 用假响应覆盖普通说明、代码围栏、截断 JSON、已成功读取后返回坏回复、合法回复、供应商异常、点开头文件与无后缀文件的读取、递归 `tree` 与 `search_under`（含截断续查、清单复用不重扫、受保护路径不出现）、完整覆盖下的否定结论与不完整覆盖下仍记未决，以及混合成功／失败；可纠正项须在同次调查恢复并复用已读证据，纠错未成仍明确未决。未读、行号或原行不匹配的伪引用不能通过；混合结果保留成功项，整轮仍未就绪，后续单项成功也不得遗漏其他未决项。本轮不实施或运行这些测试。
   - F7 恢复失败抛带原因码的 `WittyFusionRestoreError`，写错误日志，拒绝时不改存档。
   - F8 Observer 接入（§5.10）；F9 文件级循环 import 清零；F10 异常退出的证据对账（§5.9）；F11 预算续派（§5.11）。
   - F12 Fusion 权限透传（§5.13）：沙箱实现之前，专家、`~runner`、`~qs` 和原生 ACP 席位的工具执行完全继承 Main 当前的权限档、Plan 模式、受保护路径和会话授权；放行全部围栏，只按工具级询问，`full` 下给所有权限；Main 在执行意图且 `full` 下的常规 `git push`、托管测试不再被 Fusion 额外拒绝；`ask` 档专家经 Main 界面审批，等待时间不计入单轮时间；子专家的 `proceed_always` 不上浮；超出 task 路径的写入只记录、不拦截。Main 与自有循环部分在第 2 阶段，原生 ACP 部分在第 5 阶段。
   - F13 L2 席位按身份亲和绑定与专属锁定（§5.14）：新增 Researcher 内置身份；亲和取值来自专家目录（5 个内置身份与用户新增身份）；工单、QS 检查与 L2 取证按亲和与厂商规则选席；不改动 AA Index 效用公式与 L1–L3 分档曲线。
   - F14 拆除 `5a5c5dc` 的过度门禁（§5.16）：讨论态不因未取证被标 `unverified`；`get_detail` 与 `plan_init(preview=true)` 改为按需，`plan_init` 本身在 Complex 下是硬要求；计划阶段的 `source {path, line}` 与行号要求整体删除，提交前的引文复查一并删除。复杂度公式、阈值曲线与依赖图不变（设计红线 3）。
   - F15 交付回执按文件指纹签发（§5.17）：派发前记录每个 output 的基线指纹，完成时内容有变化即签发回执，不论写入来自编辑工具、shell 还是脚本。
   - F16 原生受控席的指令去重（§5.18）：Factory、Devin、Antigravity 受控席的指令、MCP 规则与工具索引只在会话首轮或有变化时下发；Factory 受控席改为持久会话，不再每轮新起进程、重放全部历史。
   - F17 身份工具在设置里选择（§5.19）：专家目录里每个身份（含内置）的工具用下拉框勾选读取、编辑、执行，或选 All 使用任意工具；删除工作类型对工具的上限。
2. **P：Provider**
   - P1 按 §3.2 和 §3.3 移动、拆分、改名；P2 中立的 `ModelInfo` 取代 `ChatGPTModel`；P3 API Key 路线进 `api/`。
   - P4 Factory 改走 ACP；Devin、Factory、Antigravity 共用 `acp/` 和 `acp/guarded.py`；改写 L3、L4 的 8 处调用。
   - P5 Factory 上下文窗口：在 ACP 会话里取（`usage_update` 或会话配置；第 4 阶段探测）。
   - P6 Droid CLI 的 ACP `initialize` 已声明会话列表、恢复、关闭、分叉、回合中途发消息、撤回和模型列表（§1 第 11 条）。第 4 阶段还要实测：受控席依赖的工具限制，用量和上下文窗口的上报，列出的会话内容，引导和撤回的线格式，登录状态能否改用 ACP 的 `auth/status`。结论写进测试。
   - P7 Antigravity 接入：按 §3.6 实现 `antigravity/` 薄兼容、设置面板 `desktop/setting/antigravity_panel.py` 和对应的前端设置页；在注册表里加一条（§3.7）。`tests/fake_agy.py` 假进程覆盖握手、会话、回合、引导、许可请求和 `-32000` 未登录分支；契约、命名、引导用例都跑 antigravity。真实 `agy` 的验收见 V9。
   - P8 Factory 引导：删除 `factory_session.py` 里写死的拒绝。随 P4 改走 ACP 后，用 `acp/turn.py` 的通用引导：回合中途发 `session/prompt`，并入当前回合。`FactorySessionProfile` 按 `_meta.factory.promptWhileRunning` 打开引导，按 `messageRetraction` 支持撤回（线格式第 4 阶段确认）；Devin 按 `cognition.ai/midTurnPrompts` 打开。会话状态对外带 `can_steer`。`tests/fake_factory.py` 改写成 ACP 假进程，并声明这两项能力。用例对照 Devin 现有的“Enter 引导进入同一回合”（`tests/test_app_devin.py`），另加三种情况：引导被拒时文字放回输入框；回合恰好结束时按普通消息发出；不支持引导的后端不提供引导。P8 同样覆盖 Fusion 受控原生席位：现在 `core/fusion/` 里没有代码取引导（只有自有循环在 `core/harness/runtime.py:329, 382` 取），Main 或专家跑在 Factory、Devin 受控席上时，回合中途的引导不会被采纳，回合结束时由 `steering.release`（`core/session/turn_lifetime.py:28–30`）退回。随 P4 在 `acp/guarded.py` 里接上同一套 `acp/turn.py` 引导；后端不支持时 `can_steer` 为假，界面不提供引导。
   - P9 后端注册表（§3.7）：各处的后端清单改为从 `core/provider/sources.py` 派生，前端经启动数据拿到；`fusion/backends.py` 的移动在这一批完成；加 `tests/architecture/test_backend_registry.py`。
   - P10 Grok 订阅接入（§3.8）：沿用已授权的设备码 OAuth（2026-12-17 去掉 Grok Build SDK 方案），使用 Grok 订阅额度，保留 WittyHarness 和 Fusion 循环，不影响 Grok API Key。
3. **E：错误与日志**：§4 全部内容，包括 `codes.json`、文档生成、多语种文案、`error.YYYYMMDD.N.log`，以及 `evals/runner.py`、受版本控制的 `sandbox/mutate_*.py` 里的匹配串。
4. **LZ：本地化**
   - 所有用户可见文案移进词表：前端约 1480 行、Python 约 1400 行写死的中文。`core` 输出稳定的消息键和参数；发给模型的提示词不算界面文案，保持原样。
   - `en-US` 和 `zh-CN` 两份词表都要完整。
   - 加一项检查：生产代码里不再出现写死的用户可见文案，确需保留的列入白名单。
   - 引导结果 `SteerOutcome` 只带原因码和参数（如 `steer.unsupported`、`steer.stopping`、`steer.empty`、`steer.attachment`），提示由词表拼出，不再把后端给的整句塞进模板。
5. **I：引擎身份**：运行时规范化为 `wittyharness`，读旧值兼容；保留 `cg:` 行键、`chatgpt:` 模型前缀和存档目录。补上漏掉的消费者：`desktop/frontend/page/reducer.ts`、`ImportWizard.tsx`、`side_request.py`、`indexed_store.py`、`session_tabs.py`、`desktop/sidebar.py`。
6. **U：显示**：Plan 徽标、提问卡、交接分割线、PDF 提示、导入向导、日志器名称等 11 处显示错误全部改正；只有确认来源是 GPT Plan 才显示 Plan，来源未知就显示未知。另有引导相关的两处：引导失败的提示里出现「。。」（后端给的理由自带句号，`desktop/ui/composer.py:305` 和 `core/session/messages.py:208` 的模板又加一个）；后端不支持引导时，输入框仍提示「Ctrl+Enter 引导」，也仍显示「引导」按钮。改为按会话的 `can_steer` 显示：不支持时不提供引导，Ctrl+Enter 也做排队，并说明原因。
   - U1 对话正文默认识别本地文件路径（§5.12），保留已有链接、代码块和媒体行为。
   - U2 专家龙头像偶发空白：用户报告个别专家的龙身空白，仅左上蓝条闪动，后面的专家头像有正常龙身。
     - **事实与边界。** `desktop/frontend/src/components/Agents.tsx:46` 使用 `DragonSprite`；`desktop/frontend/src/components/DragonSprite.tsx:7–42` 生成 Canvas 帧条，`desktop/frontend/src/styles/composer.css:93–95` 用 CSS 切帧，不是 GIF。`desktop/frontend/check/check-agents-team.mjs:634–642` 旧检查只验尺寸、像素化样式与标签，不验龙身像素。未知的 `fusionRole` 会落到 worker 造型（`dragonSprites.ts:117–119`），所以 F2 缺 `"main"` 不是空白的原因。尚未复现，不把蓝条本身当根因，也不预判缓存或裁剪问题。
     - **修正与未来验收（第 8 阶段、V6）。** 对照源帧与屏幕合成结果定位后修复，保证新建专家和状态切换后的龙身完整。未来在托管 Electron 中连续新建专家、切换状态，同时比较源帧、异常与正常头像的合成屏幕像素；龙身须完整，动态状态跨帧有变化，减少动态模式须显示完整首帧且不动。不能仅凭 DOM、尺寸、动画属性或左上蓝条变化判通过；尚未验证，本轮不实施或运行该测试。
7. **R：目录重排**：§3.4、§3.5 的 Fusion、Session、desktop/ui 分组；更正 `factory_guard.py` 里写死的旧模块路径。
8. **D：文档**：重建设计 HTML；更新 `README*`、`CONTRIBUTING.md`、`ROADMAP*`、`docs/project.md`、`docs/development.md`、`docs/knowledge.md`（过期路径全部更正）、`docs/fusion.md`、`docs/newgate-*.md`；在旧评估文档里标明已被本文取代的部分。

### 5.9 未接入的 Observer、异常退出对账与预算续派概览

- **F8 Observer（已定接入）**：只接两类在生产代码里没有替代的检测：同一调用连续 3 次返回相同结果（`repeat`），以及选配的卡住判定（`stuck`）。它们同时是 F11 自动续派的刹车。观测代码与 Observer 身份分开命名。细节见 §5.10。
- **F10 异常退出的证据对账（已定接入）**：专家会话在回合中途断掉（应用崩溃、进程被杀、连接丢失）时，看原来专家会话里的证据决定怎么推进，**绝不重发专家模型请求，也不修改被观察的工作区交付文件**（但允许写入观察证据与更新恢复账本）。
  - 冻结计划（`registry` 里的 `plans.cases`）：恢复团队后，对每个停在 “interrupted; inspect before resuming” 的阶段调用 `checkpoint_evidence.reconcile`。它不重发专家请求、不改被观察的交付文件：对已开始而没有结果的工具调用，读取现场文件事实并以 `provesCompletion=False` 写入 Drive（`checkpoint_evidence.py:44–63` 的 `store.put`）记成“事后观察”（不算完成证明），重新核对归属与绑定后调用 `commit` 更新恢复账本（`:170–188`）；阶段里已有完整的 `submit_report` 且交付物核对通过的，记下回执，推进到下一阶段，不重跑专家。
  - V1.2 工单（SQLite 的 `tasks`、`dispatch`、`delivery_bindings`、`results` 等表）：现在缺少对账。`resume.py:68–76` 已会自动作废 `phase='reserved'` 的未发出批次，但对 `phase IN ('claimed', 'started')` 的在途批次（`:77–90, :144–154`），重启后 `session_driver.observe` 因丢失进程内句柄会返回未确认状态，使 `_resume_plan` 保持 `held=1` 并返回 409（并非每次重启必发，仅在存在未确认的 `claimed`／`started` 在途批次时发生）。改为：句柄丢失时，读绑定专家的私有会话存档，并核对会话、专家、模型和项目（与 `order_checkpoint.matches` 相同）。存档里回合已结束的，按存档重建正式结果并结算；回合中途断的，按同样的规则写入事后观察（§8.1 `observations`），正式结果记 `failed`（原因码 `fusion.order.lost_run`），附证据引用，不推断已交付。新文件 `core/fusion/recovery/lost_order.py`。
  - 两条账本共用同一套观察规则和原因码。
- **F11 预算不够的续派链路（已定）**：设置页的最大步数只限制每个专家的一轮；任务累计上限只认用户在对话里显式指定的值。额度用完后先打断专家，再进入最多 600 秒、不计入预算的收尾，强制调用 `budget_handoff`。未触发累计上限或其他刹车时，Main 按交接重算预算，经既有工单授权与检查点校验后派回同一 task id 绑定的专家。逐项修复见 §5.11。

### 5.10 F8 Observer 接入

- **现状。** `core/fusion/observer.py:87–134, 211–225` 只报告、不直接操作工作区，包含 **4 类 `fact`**（`timeout`、按工具调用次数计的 `over_budget`、`out_of_scope`、`repeat`）与 **1 类选配 `judgement`**（`stuck`）。前 3 类 `fact` 生产代码目前在执行层按真实指标拦截（`work_policy` 的步数和时间额度、`session_driver` 的截止时间、`toolset.py:231–246` 的 task 路径检查）。剩下两类没有生产替代：`repeat`（同一调用连续 3 次返回相同结果，自有循环仅在 `harness/command_call.py` 给模型加一句提醒，原生席位完全不检测）与 `stuck`（前置条件是**连续 4 次工具调用事件** `STALL_ROUNDS = 4` 返回同一错误且无文件改动，不是 4 个模型回合；满足后请两个独立模型判断，都以 0.9 以上的置信度判定卡住才报告）。`core/fusion/verification_case.py:131–136` 已有将 `Observer:` 前缀暂停原因映射为诊断码 `U08` 的分支，消费端 `end.reason == "observer"` 也已存在（`core/session/turn_execution.py:328`、`core/harness/command_call.py:286–289`），且 `docs/fusion.md` 把它写成已上线功能，但开关 `fusion_gates.observer`、`fusion_observer_judgement` 没有任何生产代码读取，`Watch` 报告到暂停原因的生产链路尚未接通。
- **Observer 身份与观测代码不冲突。** 仓库里另有 Observer 内置身份：`config/agents/professors/observer.md`（`role: light`、`tools: read`），专家目录的 `observe` 工作类型以它为上限（`expert_catalog.py:75–91, 112–117`），`inject.py:31, 162, 168` 有它的首包字段与不带记忆的分支，Main 提示词在 `identity.py:56, 58` 提到“Observer report”和“Handle Observer findings yourself”。身份是给模型的说明（数据），`observer.py` 是主机侧的规则检测（代码），两者职责不同，就像数据目录 `memories` 与代码模块 `memory`。为避免同名混淆，观测代码的目标路径改为 `core/fusion/budget/watch.py`（类名本来就是 `Watch`），身份保留原名。卡住判定的两次独立模型请求使用 Observer 身份的说明作为指令；Main 照旧可按身份目录选用 Observer。`observer.md` 的说明按 F8 后的实际范围改为“盯重复调用和卡住”，`identity.py:56, 58` 的提示词按实际行为改写。
- **范围。** `Watch` 只保留重复调用（`repeat`）和卡住判定（`stuck`）。超时、按工具调用次数计的超额从 `Watch` 里删掉，交给现有执行层拦截：工具调用次数不等于推理步数，按次数判超预算会误报。越界写在 F12 之后不再拦截，也不由 `Watch` 暂停：交付记录把超出 task 路径的写入列进正式结果，作为 Main 加派 QS 的风险信号（§5.13 修复要求 8）。
- **接入点。** 自有循环专家每次工具调用结束，由 `harness/command_call.py` 把调用名、参数摘要、结果摘要、写入路径和错误交给这个专家的 `Watch`。原生席位（Devin、Factory、Antigravity）由 `acp/events.py` 的工具调用完成事件交给 `Watch`。开关 `fusion_gates.observer` 关闭时不创建 `Watch`。
- **报告之后。** 接通报告到暂停原因的生产链路，在两次工具调用之间暂停专家：自有循环用回合观察器已有的 `finish_requested` 结束本轮，原生席位发 ACP 的 `session/cancel`。保存检查点，正式结果记 `paused`，原因码 `fusion.observer.repeat` 或 `fusion.observer.stuck`，报告写进 Drive（§8.1 `watch_reports`）；冻结计划记 `Observer:` 开头的原因，复用 `verification_case.py:131–136` 既有映射产生 `U08`（不另建第二套诊断映射）。这类暂停不自动续派，由 Main 决定继续、改派或接手；Main 选择继续时，派单里要写明换了什么做法。
- **卡住判定。** 仍默认关闭（`fusion_observer_judgement`），打开时才调用两个独立模型；前置条件（连续 4 次工具调用事件同错且无改动）不满足时不发模型请求。
- **文档。** `docs/fusion.md` 按实际行为改写。
- **测试。** `tests/fusion/test_observer_wiring.py`：自有循环和原生假进程各有一例重复调用被暂停（冻结计划并验证 `U08` 可达）；开关关闭时不暂停；判定关闭时不发模型请求；判定打开时两次请求带 Observer 身份的说明；被报告的工单不自动续派；继续时回到同一专家。删除 `tests/test_fusion_observer.py:81, 97` 这类针对已移出 `Watch` 的越界写检测的用例。

### 5.11 F11 预算续派：规则与逐项修复

**现有骨架（读代码确认，未运行）。** 自有循环专家在 `order_adaptive` 开启、执行结果码为 0、没有未确认写入且回合以 `step_limit` 结束时，才尝试保存检查点（会话 id 和边界指纹，`prepare_order.py`、`order_checkpoint.py`）；捕获到有效检查点才记 `paused`。Main 可用 `task_budget(task_id, 0, last_run_result)` 重算；`resume(1, task_id)` 会重算、授权、入队并派出。派出前核对同一 task id、同一专家、同一会话、同一模型和边界指纹，首包带上次的正式结果。

**规则（用户已确认的要求与相应实施方案，尚未实现）。**

1. 设置页手填的最大步数只限制**每个专家的一轮**，不是整个任务的总步数。每次续派按新一轮重新应用上限，不从手填值扣掉本专家之前轮次或其他专家已用的步数。时间额度也按计划改为按轮计算；等待用户审批的时间不计入（F12，§5.13 修复要求 4）。单轮额度用完时触发收尾；未触发规则 2 或规则 5 时，Main 据交接重算后自动续派。现有累计扣减见缺口 6。
2. 默认没有任务累计硬上限。上限只来自用户在对话里的显式指定：Main 把它写进 `plan_init` 的 `constraints.user_limits`（Token、步数、时间、续派次数，任选），并附上用户的原话；主机核对这句原话确实出现在本会话的用户消息里，对不上就拒绝这个字段（落盘见 §8.1 `user_limits`）。到了上限，照常收尾，然后停下，告诉用户已经用了多少、还剩什么、要继续得放宽哪一项。
3. 收尾是额度之外的固定兜底，不设提前阈值。任一额度（这一轮的步数或时间，或用户的上限）用完时：
   - **先打断子代理，确认原回合停止**，再在同一专家会话发一次专用收尾请求。不让原回合和收尾并行；被打断且没有结果的调用按 F10 记事后观察。
   - 收尾请求包含专用提示词，并在工具选择层**强制指定 `budget_handoff`**；不允许执行其他工具，普通文本不算有效交接。仅提示模型调用，或仅限制可用工具但不强制选择，都不能算满足约束（缺口 7）。
   - 兜底收尾的上限是 **600 秒**，不是必须等满。到期即停止；无法确认原回合已停、无法强制指定工具，或这次请求没有产出有效交接时，回退到主机截断并保存检查点，不额外发请求。
   - 收尾的用量单独记为“收尾”，不计入这一轮的预算，也不计入用户上限，但照常记账、显示（§8.1 `usage_ledger`）。
4. 去掉内置的硬停：冻结计划每个阶段最多尝试 3 次、最多返工 2 次（`case_budget.py:14-15`），改由规则 5 的刹车判断；时间用完不再记取消（缺口 2）。单次尝试 24 小时的安全上限（`step_budget.MAX_SECONDS`）保留：它只截断一轮，截断后照常收尾、续派。
5. 不属于预算的刹车照常有效，触发时不自动续派，交 Main 决定：用户按停止；Observer 报告重复调用或卡住（F8）；连续两轮交接都没有进展（没有新的已完成项，没有文件变化，未完成项没有减少）。
6. 删除从未生效的调用次数和 Token 上限（用户 2026-12-10 定）。`fusion_max_tokens`（默认 50 万）和 `fusion_max_calls`（默认 8）在 `155553f`（2026-11-17，Fusion 首次合入）加入，但从那时起构建策略一直传 0（`155553f` 的 `app_core.py`，`0a81d6e` 之后的 `fusion_preferences.py:33-34`），设置页也从来没有入口；输入框上方的预算条只在策略本来就有上限时出现，新会话永远不会出现。删除范围是 28 个生产文件、约 130 行：
   - 设置字段及其读写（`profile.py`、`fusion_preferences.py`）；
   - `Policy.max_calls`、`max_tokens` 的运行时属性及其校验（落盘仍写兼容哨兵，见下）；`registry` 和 `task_budget` 的上限检查，以及“用量未知”标志 `unmetered`、`had_unknown`；
   - 各处按上限分支的代码：`title.py`、`debate_bridge.py`、`detail_seat.py`、`factory_seat.py`、`fusion/acp.py`、`work_policy.py`、`task_assemble.py`、`recovery.py`、`agent_team.py`，以及 `session/conversation.py`、`observe.py`、`turn_execution.py`；
   - `team_edits.update_budget`、`fusion.updateBudget` 命令、`session_presentation.py` 的预算字段、`live.ts` 的 `updateFusionBudget`、`Composer.tsx` 的预算条，以及前端类型、归约和模拟数据。
   - 测试：删除只锁定这两个上限及“用量未知就阻断”的用例（如 `tests/test_fusion_runtime.py:200, 291`、`tests/test_fusion_settings_refresh.py:249`），不改写。
   - **把“运行时移除旧上限”与“落盘格式兼容旧版回读”拆开处理：** 仓库当前读取器 `Policy.from_json`（`core/fusion/policy.py:134`）读取 `maxCalls` 时没有默认值，缺失会得到 `None` 并在 `:65–80` 因非整数被拒绝（`maxTokens` 在 `:135` 默认 `0`，两者不同）。因此新版在运行时、设置项和界面预算条中彻底移除这两个上限，但**策略与会话落盘 JSON 仍固定写出兼容哨兵 `"maxCalls": 0, "maxTokens": 0`**，新版读取时忽略其值，以保证新版创建或续写的会话副本能被旧版读取器回读（仓库读取器行为已核实，已安装 `0.4.0` exe 的互读结果由 V8 实测验证）。Token 用量照常记账。用户在对话里给的 Token 上限由 `user_limits` 实现，“用量未知就阻断”的规则只在那里保留。
7. 用量照常记账和显示：工单卡片显示续派次数、累计用量（收尾单列）和最近一份交接。

**逐项修复（文件路径按目标结构）。**

| 缺口 | 修复 | 主要文件 | 用例 |
|---|---|---|---|
| 1 没有专家写的交接：专家最后一条消息被丢掉（`prepare_order.py:108`），`remaining` 是一句固定文字，重算预算按这句话估 | 额度用完时按规则 3 进入固定兜底收尾，专家调用 `budget_handoff`，字段为 `completed`、`remaining`、`next`、`evidence`（Drive 指针）、`need_steps`、`reason`。主机校验字段齐全、证据指针可读、`completed` 与已确认的写入一致，通过后写进 Drive 和正式结果（`paused`，原因码 `budget.steps`、`budget.seconds` 或 `budget.tokens`；交接落盘见 §8.1 `handoffs`）。专家没有调用或格式不对时，回退到主机截断加检查点，标明“未由专家确认”，续派首包要求先核对状态。`work_policy.estimate` 改用专家写的 `remaining` 估算剩余工作量；`need_steps` 只作参考，结果仍受估算曲线约束，专家不能给自己批预算。 | `task/handoff.py`（新）、`tool/declarations.py`、`task/prepare_order.py`、`task/work_policy.py`、`budget/step.py`（兜底常量） | 校验通过与各种不合格；回退路径；收尾用量不计入预算；重算确实用到 `remaining` |
| 2 只有步数用完能续：时间用完记 `cancelled` 并删掉检查点（`session_driver.py:229-237`），Token 不足直接报错 | 时间：这一轮的时间用完时中止当前步骤，进入兜底收尾；兜底内没有交回才截断，但仍保留检查点并记 `paused`（`budget.seconds`），不再记取消；有未确认写入时先按缺口 5 处理。Token：只有用户在对话里给了 Token 上限才有这一项；用完时兜底收尾，然后按规则 2 停下。 | `task/session_driver.py`、`task/task_budget.py`、`task/prepare_order.py` | 步数、时间、Token 各走一遍完整链路 |
| 3 原生席位续不上：没有检查点（`order_checkpoint.py:50`），到步数上限直接失败（`fusion/acp.py:261`） | Devin、Factory、Antigravity 的额度用完时，先发 `session/cancel` 并确认原回合停止，再按规则 3 和缺口 7 收尾；能强制指定的席位经 WittyCode MCP 调用同一个 `budget_handoff`，不能强制的走检查点回退。检查点改为 ACP 会话 id 加上“能用 `session/load` 恢复”的确认；续派用 `session/load` 回到同一会话，首包与自有循环相同。删掉到步数直接失败的分支。 | `task/order_checkpoint.py`、`provider/acp/guarded.py`、`native/guard.py`、`native/tool_bridge.py` | 假 Devin、假 Factory ACP、假 agy 各一例 |
| 4 Main 不会自己续派：指引只写了“明确续作时”才 `resume`（`work_order_tools.py:105`） | 指引改为：收到原因码是 `budget.*` 的暂停后，读结果，调用 `task_budget(task_id, 0, last_run_result)` 重算，再调用 `resume(1, task_id)`；“明确续作时才 resume”只约束其他原因的暂停。`resume` 对预算暂停只取消额外的人工续派批准门槛，在检查规则 2 的用户上限和规则 5 的刹车之外，**`resume.py:43–53` 调用的 `authorize.verify`（`authorize.py:59–93`）对计划归属、前置依赖、契约输入凭据、检查点有效性及当前席位／模型授权的核对照常完整执行**，不放行时返回原因码。Main 结束回合前如果还有没续派的预算暂停，主机提醒 Main 一次。 | `tool/work_order.py`、`recovery/resume.py`、`turn/finish.py` | 自动续派到同一 task id、同一专家、同一会话；授权或检查点失效时仍拒绝；到用户上限停下；刹车时不续派 |
| 5 有未确认写入或 `remaining` 非空时会阻止进入检查点暂停路径（`prepare_order.py:67–76, 98–111` 仅在 `not remaining` 时捕获检查点，否则按退出码落入 `cancelled` 或 `failed`） | 先按 F10 的规则对未确认的写入做事后观察，把现在的文件事实写进账本；观察完照常保存检查点并记 `paused`。交接和续派首包列出这些写入“已观察、未确认”，专家续作时先核对。 | `task/prepare_order.py`、`task/order_evidence.py`、`recovery/checkpoint_evidence.py` | 未确认写入的暂停与续作 |
| 6 设置页手填的最大步数在估算时扣掉整个任务已用的步数（`work_policy.py:162-163`），时间也按任务累计扣减（`:184-192`） | V1.2 工单和冻结计划均按规则 1 算每个专家的单轮额度；不扣之前轮次或其他专家的用量。累计用量仍用于记账和核对规则 2 的显式上限。24 小时安全上限只限制一轮（规则 4）。 | `task/work_policy.py`、`budget/case.py` | 专家 A 前几轮合计已达手填步数，续派仍适用同一个单轮上限；同一计划中的专家 B 独立应用上限；手填时间按轮；显式任务上限仍能停下 |
| 7 收尾需要在请求层强制指定工具，不能只靠提示词或权限回调 | 自有循环由协议适配层传递强制工具选择，并验证最终的 `budget_handoff` 调用。原生席位须验证能强制指定该工具并拦住其他工具；仅有 ACP 许可回调或收尾提示不算支持。不满足时按规则 3 回退。 | `task/handoff.py`、`provider/common/`、`provider/acp/guarded.py` | 检查协议实际发出的强制工具选择；只执行 `budget_handoff`；不支持强制的席位不发无约束的收尾请求，保留检查点 |
| 冻结计划 | `budgetReview`（U04）不再等批准：读同一份交接，按规则 2、5 自动续派；`MAX_ATTEMPTS`、`MAX_REPAIRS` 改由规则 5 判断。 | `budget/case.py`、`plan/verification_case.py` | 冻结计划的预算暂停与返工 |

测试集中在 `tests/fusion/test_budget_handoff.py`（含跨轮、跨专家的单轮额度；先打断、后强制工具的一次收尾；用假时钟验证 600 秒到期即回退；无效交接不重试；兜底单独记账；用户上限来源核对；旧上限字段兼容读取）和 `tests/fusion/test_observer_wiring.py`，进程级用例并入 V4。

### 5.12 U1 对话正文中的本地路径自动链接

- **默认开启，只改显示。** 用户发出的消息和助手正文里的 Windows／POSIX 绝对路径、项目相对路径、带 `:行号` 或行号区间的引用，在边界明确时显示为文件链接。相对路径按该会话的项目根解析，点击沿用已有的 `PathRef` 和右侧文件预览；渲染时不查文件、不访问网址，点击后才按现有规则读取或提示。旧对话重新显示即可生效，不改消息原文、存档、复制内容或模型上下文。
- **已有链接优先。** 助手在 Markdown 解析后的普通文本节点识别路径，不先对原始 Markdown 作替换；跳过显式链接、引用式链接、自动网址链接、图片／视频、行内代码和围栏代码，原有反引号路径照旧由 `PathRef` 处理。用户气泡保持原有的纯文本显示语义，仅在非链接文本中识别路径。`https://…`、`localhost:端口` 等地址先识别，不把 URL 里的 `docs/a.md` 误当文件；不改已有链接的显示文字和目标，不渲染嵌套链接。路径外的中文标点、括号不并入目标，文件名中的合法括号等字符保留；边界有歧义时保留原文。流式文本没有确定右边界时暂不链接，消息结尾也作为有效边界。
- **入口与验收。** `Transcript.tsx`、`blocks/Markdown.tsx` 和 `lib/pathref.ts` 复用同一个路径识别规则；只在对话正文启用新识别，不改变 Markdown 文件预览等其他位置。前端用例覆盖绝对／相对路径、行号、中文标点、分片输出，以及同段已有链接、URL、代码、媒体不被抢占或重复链接；V6 用 Electron 点击实际文件和旧链接，核对右栏打开目标与定位行号，重开旧对话时显示相同。

### 5.13 F12 Fusion 权限透传：沙箱前集成 Main 权限，不设写入围栏

**用户裁定（2026-12-10）。** 沙箱先不接（接入是大工程）。现在放行全部围栏：权限完整透传到专家，集成 Main 的权限，只按工具级询问（Main 当前档位决定每次工具调用是允许还是询问），`full` 下给所有权限，不设 task 写入围栏；子专家的「本会话始终允许（`proceed_always`）」不上浮到 Main 会话。第六版整合的补充说明（§二.3、§二.4）中，Main 放行、专家与 `~runner` 的 shell、`ask` 档审批、原生 ACP 对齐均已在下文；其中两项经用户 2026-12-10 再次确认不采纳：§二.4.4 的 `proceed_always` 上浮共享，§二.4.5 的“编辑工具、shell、脚本及子孙进程的越界写在生效前受阻”（没有接入的沙箱就做不到，见 §1 第 12 条）。§二.4.1 要求的“切档时同步子会话 `autonomy`、`_tools.level`”不需要：专家裁决读的是 Main 的实时档位（现状第 5 条）。

**现状（对照 `dev@33782ea` 只读核对，未运行）。**
1. **Main 在 `full` 下仍被拦截：** `core/harness/toolset.py:266–280` 把非只读 shell 归为 `changes`，并在 `:289–296` 读取 Main 当前权限档之前先调用 Fusion 意图守卫；`core/fusion/turn_flow.py:154–162` 又把执行意图下 Main 的直接操作限于 Complex 判定之外的 `create_file`、`edit_file` 和地图编辑，其他变更一律要求工单，导致用户在 `full` 且执行意图下连 Main 的常规 `git push` 或托管测试都被拒绝。
2. **专家和检查席的 shell 被锁成只读：** `core/fusion/worker_order.py:82–86` 对所有工单（含 `~runner`、`~qs` 检查工单，`core/fusion/checks.py:39–40`）写死 `read_only_commands=True`，`core/harness/toolset.py:247–261` 因此拒绝一切非只读命令。这与身份文件矛盾：`config/agents/professors/coder.md` 给 Coder `read, edit, exec`，`runner.md`、`quality-sampler.md` 给 `read, exec`。`runner_shell` 只决定 shell 的超时由工单截止时间管理（`toolset.py:154–161, 506–515`），不是权限开关，目前从未打开。
3. **编辑工具和 MCP 工具有 task 路径围栏：** `toolset.py:231–246` 拒绝 `frozen_paths` 以外的编辑，以及不能证明只读的 MCP 工具。执行路径上没有操作系统沙箱（§1 第 12 条；`desktop/sandbox/` 原型未接入），这道围栏本来就管不住 shell、脚本和子孙进程。
4. **`ask` 档写授权被清零：** `core/fusion/prepare_order.py:141–162` 写死 `WRITING_LEVELS = ("code", "full")`，在 `ask` 档把 `writes` 置为 `()`，说明写着“专家不能问用户”；专家于是从不产生审批请求，已有的审批通道（`conversation.py:313` → `agent_team.py:247` `answer_agent_permission`）在工单里用不上。
5. **切档：** 专家每次裁决都读 Main 的实时档位，并合并 Main 的 `remembered`（`toolset.py:297–300`）；切档时 `conversation.py:601–607` 清空专家的 `remembered`。子会话自己的 `_tools.level`（`conversation.py:544`）在这条路径上不起作用。唯一的快照是 `prepare_order.py:161–162` 派单时按当时档位决定 `writes`。
6. **原生 ACP 席位：** Devin、Factory 受控席只自动放行 WittyCode 私有 MCP 工具，其余许可请求一律取消（`core/fusion/acp.py:515–535`）；私有工具桥的调用走 HarnessTools 的权限与证据机制（`acp.py:12`）。
7. **批准不回传：** `toolset.py:125, 395–407` 规定专家使用 Main 的实时档位和授权，自己的批准只记在自己的 `remembered`。这一设计保留。

**修复要求（尚未实施）。**

1. **原则。** 沙箱接入之前放行全部围栏。专家（自有循环专家、`~runner`、`~qs`、原生 ACP 席位）的工具执行完全继承 Main：当前 `ask / code / full` 档位、Plan 模式、受保护路径（`protected_tool_paths()`）和 Main 已有的会话授权。询问只发生在工具级：Main 当前档位对这次工具调用的裁决是询问时才弹审批，`full` 下全部放行。task 的 `paths` 只用于规划、写路径互斥与依赖排序、交付核对和风险信号，执行时不拦截。身份文件的 `tools:` 字段是用户在 `config/agents/professors/*.md` 里写的角色工具集（例如 QualitySampler、Runner 没有编辑工具），不是 Fusion 加的围栏，用户改文件即可放开。将来接入沙箱时，写入范围约束另立需求，不在本计划内。
2. **Main 沿用会话本身的工具／审批档。** 用户已明确授权、当前为执行意图且权限为 `full` 时，Main 的常规 `git push` 或托管测试按会话规则执行，不能仅因处在 Fusion、被归为 `changes` 或不是文件编辑工具而拒绝。执行意图下 Main 的 shell 与 MCP 调用按会话权限裁决；Fusion 守卫只保留三条：问答／计划意图的非执行语义；执行意图下 Main 用编辑工具（`create_file`、`edit_file`、地图编辑）改项目文件之前，本轮必须已有 `plan_init` 绑定的计划（复杂度在这里算出）；Complex 计划由工单实施，Main 不直接编辑（`turn_flow.py:154–162`）。Simple 计划下 Main 的直接编辑不再限于计划的文件清单，删除 `turn_flow.py:163–176` 的范围与普通文件检查。`full` 不把问答／计划意图变成执行授权。
3. **专家。** 删除 `worker_order.py:85` 的 `read_only_commands=True` 与 `:84` 的 `frozen_paths` 绑定，随之删除 `toolset.py:231–261` 里只为工单服务的围栏分支与文案，以及 `worker_order.py:70–76` 首包里“shell 只允许只读命令”的说明；工单一律打开 `runner_shell`，shell 超时由工单截止时间管理。`~runner` 因此能跑验收命令；`~qs` 按 QualitySampler 身份没有编辑工具，命令按 Main 档位执行。Runner 身份同样没有编辑工具（`runner.md` 为 `tools: read, exec`），所以 `~runner` 不能用编辑工具改交付文件；补充说明要求的“`~qs` 只许只读命令、`~runner` 的 `frozen_paths=()`”在沙箱接入前不另设，两者的 shell 与 Main 同权。
4. **`ask` 档走审批，等待不计时。** 删除 `prepare_order.py:141–162` 的按档位清空与 `WRITING_LEVELS`，改写 `:142, :150–151` 的说明。专家遇到需要确认的调用返回 `ASK`，审批卡经 `agent_prompts` 显示在 Main 界面（Main 在 `wait_work_notice` 等待时也显示），用户经 `answer_agent_permission` 作答。**等待审批的时间不计入这一轮的时间额度**：等待期间暂停工单截止时间，等待时长单独记账（§8.1 `usage_ledger.approval_seconds`）。
5. **批准不上浮。** 子专家选「本会话始终允许」只记在该专家自己的 `remembered`（保留 `toolset.py:125` 的设计）；Main 已有的会话授权照旧向下生效。另一个专家遇到同类操作照常询问。
6. **切档立即生效。** 删除修复要求 4 里的派单快照后，切档对专家的下一次工具调用立即生效，不需要另行同步子会话的 `_tools.level` 或存档；切档时清空专家 `remembered` 的现有行为保留。
7. **原生 ACP 席位。** 所有 ACP 许可请求（私有 MCP 工具桥的调用和原生工具）都按 Main 当前档位裁决：`full` 允许，`ask` 转 Main 界面，`code` 按调用类别。删除 `acp.py:515–535` 只放行私有工具桥、其余一律取消的做法，以及原生席位的工具白名单（`native/guard.py` 只留报告与路由提交守卫）。Antigravity 同样保留原生工具，许可请求由 `antigravity/policy.py` 映射；agy 自行放行、不发许可请求的操作不另行拦截（§3.6）。原生工具不经过 WittyCode 自己的受保护路径检查与写入记录：交付回执靠 F15 的指纹；修复要求 8 的越界写清单只覆盖经 WittyCode 工具的写入。
8. **越界写只记录、不拦截。** 超出 task `paths` 的写入照常生效；编辑工具写到 task `paths` 之外的文件由交付记录（`order_evidence.evidence` 的已确认写入、`delivery_writes`）列进正式结果的“超出 task 路径的写入”，shell、脚本和子进程的写入无法可靠归属，只作为未归属观察列出（用户 2026-12-17 裁定），作为 Main 加派 QS 的风险信号（`identity.py:56` 已把 out-of-scope changes 列为抽检信号），不暂停、不判失败。
9. **问答／计划意图与 Plan 模式不提权。** Main 处于 Plan 模式时专家同样只能读和运行只读命令（`toolset.py:298` 已合并 `parent.plan`）。

**删除围栏测试。** 下列测试只锁定本节要拆掉的围栏，直接删除，不改写：`tests/test_fusion_session_driver.py:287–321`（授权目录外不得写、只读 shell）、`tests/test_fusion_acp.py:29`（原生工具一律拒绝、只留私有工具桥）、`tests/test_fusion_acp.py:247` 中原生工具被拒的用例。新增的 `tests/fusion/test_permission_passthrough.py` 只验证放行后的行为：`full` 下专家能跑测试、写文件；`ask` 下审批卡出现、等待不计时；切档立即生效；原生席位的许可请求按档位放行；超出 task 路径的写入出现在正式结果里。整体验收见 V11。本轮只改计划，不修改或运行这些测试。
**分批。** 修复要求 1–6、8、9（Main、自有循环专家、检查席、`ask` 档审批、切档、越界写记录）放在第 2 阶段，与 F14、F15 一起先做（补充说明 §三.3 的落地顺序）；修复要求 7（原生 ACP 席位）依赖第 4 阶段的 ACP 收敛，留在第 5 阶段。

**将来接入沙箱（不在本计划内，用户已定先不接）。** 把 `desktop/sandbox/` 接成写入边界之前要先解决：PowerShell 能在容器里运行，或 shell 工具改用能在容器里运行的解释器；公共 API 支持按 task 路径授予可写（MXC 已有多条 `readwritePaths`）；需要网络的命令（如 `git push`）留在沙箱外按 Main 权限执行；MXC 依赖的安装与签名校验；按 L7 把模块移到 `core/`（现在在 `desktop/`，`core` 不能 import）。接入之后，再另立“task 写入范围”的硬边界需求。

### 5.14 F13 L2 席位按身份亲和绑定与专属锁定（不改效用公式）

- **问题与原则。** L2 候选池同时承担代码实现（Coder）、独立盲审（QualitySampler）与科研／算法探针及深层取证（Researcher）等职责，而同代大模型特长分化显著（例如某模型科学探针能力强，但做 QS 盲审或主力实现时易自行脑补不存在的防御限制）。目前 `Policy.workers`（`core/fusion/policy.py`）、`work_policy.place`（`core/fusion/work_policy.py:64–98`）、`checks.py`（`:126–163`）与 `detail_seat.py`（`:101–106`）将所有 L2 模型视为同质池，无法指定某模型的擅长身份。改造**不修改** `model_selection.py` 的效用公式 $U = x \cdot \text{score}/5 - (1-x) \cdot \text{cost}/5$，也**不改动** `router.py` 的 L1–L3 有理阈值分档曲线，不在效用值上叠加人为加分；工单与取证采用“先按亲和分层筛候选子池、子池内原样执行既有 AA Index 与 Cost 排序”，QS 检查按用户定的顺序（下文）。共用的分层逻辑放在 `core/fusion/routing/affinity.py`。
- **Researcher 身份（第 5 个内置身份）。** 新增 `config/agents/professors/researcher.md`：`name: Researcher`、`role: worker`、`tools: read, exec`（默认值，用户可在身份文件里改），说明为“用实验和证据回答研究与算法问题，产出数据与结论，不交付生产代码”。独立映射：专家目录的 `research` 工作类型改以 Researcher 为上限（`expert_catalog.py:84–91` 现为 Runner），`_BUILTIN_WORK_TYPES` 增加 `Researcher: research`；同步补上 `identity.py:69` 的 `_DEFAULT_NAMES`、`inject.py:27–32` 的首包字段（同 Coder）、前端龙巢图（`desktop/frontend/src/lib/dragonNestArt.ts` 与 `build/generate_dragon_nest.py`）、本地化，以及安装时复制到 `%APPDATA%\WittyCode\agents\professors`。目录里已有的 `research` 类条目改以 Researcher 为上限，它们自己的身份头只能收紧、不能放宽这个上限。
- **亲和取值与目录联动。** `team/policy.py` 的 `Policy` 新增可选映射 `affinities: Mapping[str, SeatAffinity]`（默认 `{}`），键为 L2 候选模型页 ID，值为 `{identity: <专家目录 stable id>, exclusive: bool}`。可选值来自专家目录快照：5 个内置身份（Coder、Runner、QualitySampler、Observer、Researcher，机器名不变）加用户新增的身份；设置页从目录读取，用户新增身份后立即出现在可选值里。未设置即“无亲和”。身份被删除或停用后，引用它的亲和按“无亲和”处理并在设置页标出。未配置时选席结果与现行逻辑完全一致；`0.4.0` 的 `Policy.from_json`（`policy.py:124–141`）按固定键名取值，忽略未知键，读得懂新版写出的策略（回存丢失见 V8）。
- **任务身份。** `plan/plan_init.py` 的任务字段（`:35–46`）与 `tool/work_order.py` 的声明增加可选 `identity`（目录 stable id，缺省 Coder），冻结计划时连同目录版本写进 §8.1 的 `task_identity`；`task/prepare_order.py:177–185` 调用 `assign_workstream` 时带上该身份（现在不带）。检查工单的身份固定为 Runner 或 QualitySampler（`checks.py:39`）。
- **工单与取证选席。**
  - `work_policy.place(ordinal, identity)` 在 L2：先剔除 `exclusive=True` 且身份不符的模型，再按“身份相符 → 无亲和 → 其余非专属”取第一个非空子池，交给原 `rank_order_pool(policy.preference, "L2", offers)` 决胜。L2 全被专属锁定时，沿用 `work_policy.py:79–97` 已有的 L2↔L3 回退；都没有可选模型时沿用现有的 409，原因码 `fusion.seat.no_eligible_affinity`。
  - `detail_seat.investigate` 在 L2 按“Researcher → 无亲和 → 其余非专属”挑选非原生直接受控模型，不再固定取 `policy.workers` 首项。
  - 前置讨论的 L2 选席（`debate_bridge`）不变。
- **QS 检查选席（用户定的顺序，`routing/review_seat.py`）。**
  1. 去掉作者模型（`c.key != author.key`，作者绝不自审），去掉专属于其他身份的 L2 模型。
  2. QS 先只在 L2 里挑。看与作者不同厂商的 L2（厂商已知且不同，同 `review_seat.py:106` 的判定）：其中有亲和为 QualitySampler 的，从它们里选；没有，就从这些异厂商 L2 里选。
  3. L2 全是同厂商（或厂商未知）：其中有亲和为 QualitySampler 的，从它们里选。
  4. L2 全是同厂商且没有 QS 亲和：任何 L2 都不能当 QS。按质量滑条转席：`preference >= QUALITY_LEAN`（50，`review_seat.py:26`）转 L1，否则转 L3；此时忽略亲和，在该席位里异厂商优先。该席位除作者模型外没有可选模型时，改用 L1、L3 中的另一个；都没有则无独立检查（现有的 `None`）。
  5. 每一步选中的子集内，沿用现有排序：`_by_preference` 的质量／成本取向；指数容差 `TOLERANCE` 只用于子集内优先与 `weaker` 标记（低于作者 5 分以上的仍可当选，回执标出两者指数），不再先于厂商筛选。这是对现有 `review_seat.choose` 顺序的有意改变。
- **Runner 检查选席。** 用户未另定规则：沿用现有 `review_seat.choose` 的顺序，只在现有规则选中的同一档里优先亲和为 Runner 的模型，并剔除专属于其他身份的 L2 模型。
- **持久化链。** `desktop/setting/profile.py` 新增 `fusion_affinities` → `desktop/setting/fusion_preferences.py` 的 `session_policy` 传入 → `Policy.to_json`／`from_json` 写读 `affinities` → 保留团队快照（`continuity.py`）。§8 的读写对称覆盖这条链。
- **界面与验收。** Fusion 设置页的 L2 候选模型行增加身份选择（列出专家目录全部身份）与「仅限该身份」开关。新增 `tests/fusion/test_identity_affinity.py` 覆盖：未配置等价；身份相符优先；同身份多模型按 AA Index 决胜；QS 四步顺序（异厂商有／无 QS 亲和、全同厂商有 QS 亲和、全同厂商无亲和按滑条转 L1／L3 且异厂商优先、转入的席位无可选时换另一席）；作者模型绝不自审；专属锁定不跨身份兜底；用户新增身份出现在可选值并能命中；身份删除后按无亲和处理；`detail_seat` 优先 Researcher；Researcher 身份的目录映射与首包；`Policy` 读写对称与旧版兼容（V8）。

### 5.15 F6 取证查询：结构化协议与递归查询边界

- **读取边界与 Main 一致。** 取证席只能读项目内、不在受保护路径（`protected_tool_paths()`，`core/session/model_engine.py:276–291`）里的普通文件，不跟随链接和重解析点（沿用 `open_local`）。去掉 `detail_seat.py:53, 64` 按点开头和按后缀的拒绝；含 NUL 或不是 UTF-8 文本的文件按“不可读文本”跳过并在结果里标出。单文件读取仍按现有 512 KiB 上限分段读。
- **操作。** 结构化协议声明这些查询和一个完成回执，字段与类型由请求层声明、主机校验，坏回复在同次调查的步数内反馈纠错：`list`（一层目录，现有）、`read`（文件分段，现有）、`search`（单个文件内查字面文本，现有）、`tree`（递归列出某目录下的文件）、`search_under`（在某目录下递归查字面文本）、`finish`（完成回执，三种结论见 F6 (c)）。
- **递归边界（用户要求不能每次查询都递归全扫整个项目文件夹）。**
  1. 递归查询必须显式给出目录 `under`；`"."` 表示项目根，允许但不是默认，由模型按问题选最窄的目录。
  2. 文件清单每个 Get Detail 回合只建一次：同一个 `DetailDispatch` 的所有问题共用，来源与 Main 的搜索工具相同（`core/tool/file_inventory.py`：Git 已跟踪与未忽略的未跟踪文件；非 Git 项目按 `SKIP_DIRS` 遍历），再去掉受保护路径。`tree` 和 `search_under` 都在这份清单上按目录前缀筛选，不重新遍历目录。
  3. 文件内容按回合缓存（路径、大小、修改时间不变即复用），重复或缩小范围的搜索不重读文件。
  4. 单文件的搜索规则与 Main 的 `grep` 一致（`core/tool/file_search.py`，单文件 2 MiB 以内的文本）。每次结果按现有回复预算（`detail_seat.py:179` 的 14000 字符）截断，超出时返回 `truncated`、续查位置 `after`、已覆盖的文件数和还没覆盖的子目录，由模型缩小范围或续查，不另设文件数上限。
  5. 每次递归搜索在取证账本里记一条覆盖记录：目录、搜索文本、清单中该目录下的文件数、实际搜过的文件数、跳过的文件（过大、非文本）及原因、是否完整。
- **否定结论。** “已核实无匹配／不存在”回执必须引用一条完整覆盖（没有截断、没有未搜的子目录）的记录，并写明覆盖范围和跳过的文件；覆盖不完整只能记未决。单文件内无匹配可以引用单文件 `search` 记录。
- **代码位置。** 查询执行、清单与内容缓存、覆盖账本放在新文件 `core/fusion/discussion/detail_query.py`；`detail_seat.py` 只留调查循环，`detail_evidence.py` 增加覆盖记录的核对；协议回归放在 `tests/fusion/test_detail_protocol.py`。

### 5.16 F14 拆除 `5a5c5dc` 的过度门禁（取证、预览与源码行号）

- **来源。** 用户 2026-12-10 提供的《补充修正说明：拆除 `5a5c5dc` 过度防御圈与权限传递收口》§二.1、§二.2，确认时选择“降为按需”。它取代第五版 F6 中“讨论链路不变”的写法。
- **现状（对照 `dev@33782ea` 核实）。**
  1. 讨论态：`core/fusion/turn_flow.py:231–232` 在 `:233` 判断讨论意图之前先要求取证就绪，未就绪就由 `turn_finish.py:69–72` 把本轮标成 `unverified`。
  2. 死锁：`detail_dispatch.py:197` 同一问题最多问 2 次，之后一直是 `unknown`；`turn_flow.py:64–69` 要求本轮全部问题已核实才算就绪；`turn_flow.py:132–137` 不就绪就拒绝 `plan_init`。一个诚实的未决问题会让本轮再也不能提交计划。
  3. `plan_init` 前置：`plan_init.py:123–124` 要求先 `preview`；`turn_flow.py:132–137` 要求取证就绪；`turn_flow.py:212` 只有取证就绪时才把提交的计划绑定到本轮，否则后续派工与完成判定都找不到计划（`turn_flow.py:140–141, 236–237`）。
  4. 源码行号强校验：`plan_complexity.py:44–73` 要求 `files`、`relations`、`acceptance` 每一项都带 `source {path, line}` 且命中 `verified_sources`，否则 400；`plan_graph.py:46–55, 113–114` 对 `inputs` 同样要求。
  5. 整批作废：`turn_flow.py:178–207` 的 `before_plan` 发现任何一条已核实引文所在行变了，就停掉并重建整个 `DetailDispatch`，要求重新取证。
  6. 提示词：`work_order_tools.py:45–53, 108–109`、`router.py:519–525`、`debate_bridge.py:165, 213` 把“先 Get Detail、先 preview”写成必经步骤。
- **修改（尚未实施）。**
  1. 讨论态：`completion_problem` 不再要求取证就绪；讨论意图（不调 `get_detail`，或诚实报告 `unknown`）直接正常结束，不标 `unverified`，但仍不得把 `unknown` 说成已核实。计划与执行意图的完成判定只看本轮是否绑定了有效计划（`turn_flow.py:235` 起的既有检查），不看取证是否就绪。
  2. 按需与必需：`get_detail` 与 `plan_init(preview=true)` 改为按需：删除 `plan_init.py:123–124` 的检查与 `api.plan_previewed`（`protocol.py:53`、`turn_flow.py:54`）；删除 `turn_flow.py:132–137` 对取证就绪的要求；`turn_flow.py:212` 去掉 `and self.ready`，提交成功即绑定。`plan_init` 本身不是按需：执行意图下 Main 用编辑工具改项目文件之前，本轮必须已有它绑定的计划（§5.13 修复要求 2）；复杂度在这里算出，Complex 计划必须经工单实施。
  3. 删除计划阶段的来源与行号，保留计算链：`files`、`relations`、`acceptance` 与复杂度公式是拆不拆任务的依据，保留；只删掉它们的 `source` 字段（`plan_complexity.py:44–73` 的 `source()` 与各行字段集，`plan_graph.py:24–29, 46–55, 113–114`）和整条 `verified_sources` 链（`protocol.py:49`、`turn_flow.py:55, 70–73`、`plan_init.py:150, 157`，以及 `plan_complexity.calculate`、`plan_graph.derive` 的参数）。依赖与关联的计算不需要行号：`relations`（跨模块调用关系，即公式里的 $x-1$）由主机粗略地从 `files` 里已有文件开头的 import 区读出（Python 的 `import`／`from … import`，TS／JS 的 `import … from`），按“文件所在模块 → 被导入的项目内模块”去重，只算跨模块的对；Main 声明的关系（例如新建文件的）并入后再去重；新建文件没有文件头可读，只用 Main 的声明。`files` 是规范化的项目相对文件路径，task 的 `paths` 出现在 `files` 里（`plan_complexity.py:76–79`），`acceptance` 至少一项（`:74–75`，去掉“Evidence-backed”的说法）。`plan_graph` 里没有生产者的 input 视为已有文件：路径规范、合法，主机打开文件确认存在即可；既不存在又没有生产者时报出这条 input，因为依赖图算不出来。这是粗略计算，计数口径与公式按实测再调整。
  4. 删除引文复查：`turn_flow.py:178–207` 的 `before_plan` 整段删除，`turn_tools.py:90–92` 不再调用它；提交计划前不再核对取证引文。
  5. 提示词同步：`work_order_tools.py:45–53` 删掉 `source` 与行号的说明；`:108–109`、`router.py:519–525`、`debate_bridge.py:165, 213` 改为“需要证据时用 Get Detail；preview 可以查看候选；执行前先 plan_init”，不再把取证与 preview 写成必经步骤。
  6. 不变：复杂度公式与阈值曲线；Complex 计划走工单；依赖图的推导、环检测与写重叠检测（设计红线 3）。
- **测试。** 锁定旧门禁的测试直接删除，不改写：`tests/test_fusion_plan_candidates.py:32`（未 preview 提交必须 409）、`tests/test_fusion_plan_complexity.py:72`（未核实来源必须拒绝）、`tests/test_fusion_plan_graph.py:44`（已有 input 必须带已核实来源）、`tests/test_fusion_detail_flow.py:81–114, 164–181` 中取证前 `plan_init` 被拒、讨论态标 `unverified`、“Verified source changed”整批作废的断言，以及 `tests/test_fusion_detail_seat.py:55` 中点开头路径和后缀被拒的用例。`tests/test_fusion_contract_dispatch.py`、`tests/test_fusion_completion_gate.py`、`tests/test_fusion_plan_complexity.py`、`tests/test_fusion_detail_flow.py` 等夹具里的 `source` 与 `verified_sources` 一并去掉。不新增针对死锁或拒绝路径的测试，只补正向行为：讨论态不调 `get_detail` 正常结束；未取证、未 preview 直接 `plan_init` 成功绑定并按 $H \ge T$ 判定；`relations` 从已有文件开头的 import 区算出，并与 Main 的声明合并去重；Complex 计划经工单完成实施。
### 5.17 F15 交付回执按文件指纹签发，不看写入工具

- **来源。** 补充说明 §二.5。
- **现状。** `core/fusion/contract_receipts.py:69–74` 只在正式结果的 `completed` 里出现 `"create_file <path>"` 或 `"edit_file <path>"` 时，才为该 output 签发回执。F12 放开 shell 后，shell、脚本或格式化工具生成的 outputs 拿不到回执，下游的 `verify_inputs`（`authorize.py:73–79`）和完成判定会误判为未交付。
- **修改（尚未实施）。** 派发时用 `plan_graph.fingerprint`（SHA-256，`plan_graph.py:164–172`）记下该 task 每个 output 的基线指纹，文件不存在记为空，写进 §8.1 的 `delivery_baseline`。任务以 `completed` 结束时重新取指纹，与基线不同（新建或内容变化）就签发回执，不论写入来自编辑工具、shell 还是脚本；内容没变的 output 照旧不签。工具说明要求把所有改动文件列为 outputs（`work_order_tools.py:53`），这条规则不变。检查工单的固定指纹逻辑（`contract_receipts.py:65–67`）不变。
- **边界说明。** 沙箱接入前不设写入围栏（§5.13），所以另一个专家越界改了这个 task 的 output，也会被算进本 task 的回执；F12 会把每个专家用编辑工具写到自己 task 路径之外的文件列进它的正式结果（shell 等写入只作未归属观察），由 Main 判断。`plan_graph` 已禁止两个 task 的写路径重叠（设计红线 3），正常计划里不会出现这种情况。
- **测试。** `tests/test_fusion_contract_dispatch.py` 增加：shell 写出的 output 拿到回执；内容未变不签；下游按依赖放行。

### 5.18 F16 原生受控席的指令只在首轮或变化时下发

- **来源。** 用户观测 Factory 实际收到的消息后指出，每次对话都会重新带上 Agent 身份与 `AGENTS.md` 的内容；下面是对照 `dev@33782ea` 的核实。
- **现状。**
  1. 每轮指令：`core/session/turn_execution.py:156–173` 每轮用 `prepare_instructions` 生成完整指令：工作流、语言、环境、权限、技能、MCP 服务说明、WittyCode 全局 `AGENTS.md`（`core/prompt/instructions.py:340–344`）、项目 `AGENTS.md`（`:345–361`；Main 会话 `include_project_rules=True`，`turn_execution.py:171`）以及 Fusion 段落。自有循环用的是 `pack.cached`：前缀稳定，变化只按段追加（`core/prompt/turn_instructions.py:24–31`、`instructions.py:376` 的 `changed_context`）；原生受控席拿的却是每轮重建的整份 `pack.current`（`turn_execution.py:227–228`）。
  2. Fusion 受控 Factory 席：`core/fusion/factory_seat.py:9` 写明“没有受控的原生恢复，每个 prompt 都带主机当前的压缩视图”；`:87–112` 每轮经 `_seat` 新起一个受控 droid 进程，prompt 是整份指令 + 全部历史（`history[:-1]`）+ 本轮请求。指令和历史每轮全量重发。
  3. Fusion 受控 Devin 席：`core/fusion/acp.py:762–772` 复用同一 ACP 会话时，`:852–869` 每次 `session/prompt` 仍把整份指令、MCP 使用规则和完整的私有工具索引 JSON 拼在最前面；历史部分只发检查点 `upto` 之后的增量（`:803–821`），这部分是对的。
  4. 重复只来自 WittyCode：受控席的 CLI 都在空目录里启动（Factory：`core/fusion/factory_guard.py:377–384` 的 scratch `workspace` 与隔离 `home`；Devin：`acp.py:642` 的 `root`），CLI 自己不会再读项目 `AGENTS.md`。普通单会话 Factory（`core/provider/factory_session.py:352–380`）只在首轮附记忆摘要，之后只发正文和 hook，没有这个问题。
- **修改（尚未实施，随 P4 在 `core/provider/acp/guarded.py` 统一实现，Factory、Devin、Antigravity 共用）。**
  1. 按 ACP `sessionId` 在会话存档里记下已下发的指令分段摘要（复用 `instruction_snapshot` 的分段）和工具索引摘要。会话的首个 prompt 发整份指令、MCP 使用规则和工具索引；之后每轮只发有变化的段落（与 `changed_context` 相同的“只追加替换段、删除的段落明确标出”规则）和变化后的工具索引；都没变时只发 `upto` 之后的增量历史和本轮请求。
  2. 会话恢复：`session/load` 成功就沿用已下发记录，不重发；无法 load、只能新开会话时清空记录，首个 prompt 重新整份下发。
  3. Factory 受控席随 P4 改为持久 ACP 会话：首次 `session/new`，之后复用，进程重启用 `session/load`；不再每轮新起进程、重放全部历史，和 Devin 一样只发增量。
  4. 首包里的席位职责与“优先用 WittyCode 工具”的规则同样按此下发（§3.6）。
- **测试。** 新增 `tests/provider/test_acp_guarded_prompt.py`，用假 ACP 进程记录每次 `session/prompt` 的正文：第二轮不含未变的指令段与工具索引；改一处 `AGENTS.md` 或技能后只出现该段；`session/load` 恢复后不重发；load 失败的新会话重发整份；Factory 受控席连续两轮只起一次进程。V9 真机对比首轮与后续轮次的输入 Token。

### 5.19 F17 身份的工具在设置里选择（含 All）

- **现状。** 身份文件头的 `tools:` 只认 `read`、`edit`、`exec`（`core/fusion/identity.py:76, 112–123`）。`core/harness/toolset.py:189–215` 按它过滤：非只读 MCP 工具算编辑，共享记忆只放行检索和读取，向用户提问、计划提交、历史召回对身份一律拒绝。设置里的专家目录（`desktop/frontend/src/components/ExpertCatalog.tsx`）只能在 Markdown 头里手写 `tools:`，并写明“类型决定权限上限；Markdown 只能收紧，不能抬高”（`:271`）；`identity.py:168–191` 的 `parse_controlled` 拒绝超过工作类型上限（`expert_catalog.py:84–91`）的工具。
- **修改（尚未实施）。**
  1. 专家目录里每个身份（含内置身份）增加“工具”下拉框，可勾选或取消读取、编辑、执行，另有 All 选项；选择写回身份文件的 `tools:`（`all`，或逗号分隔的种类），也仍可手改 Markdown。
  2. All 表示该身份不做工具过滤：会话里提供的工具都能用，包括非只读 MCP、共享记忆写入、向用户提问和历史召回。专家向用户提问经已有的专家提问通道显示在 Main 界面（`conversation.py:316` → `agent_team.answer_agent_question`）。
  3. 删除工作类型对工具的上限：`parse_controlled` 不再因工具超过上限而拒绝（`identity.py:183–186`），`ExpertCatalog.tsx:271` 的说明同步改掉；内置身份的工具也能在设置里改。工作类型只用于分类与新建时的默认工具。
  4. 不选 All 时沿用现有映射（MCP 只读算读取、其余算编辑）。
- **测试。** 删除锁定上限的测试：`tests/test_fusion_identity.py:217`（拒绝抬高）、`tests/test_fusion_expert_catalog.py:190`（Observer 不能放宽）、`:94` 中内置身份能力固定的断言。补正向用例：设置里勾选后写回 `tools:`；All 下各类工具可用；改内置身份的工具后，新开的专家按新工具运行。V6 实看设置页的下拉框。

## 6. 测试接入与用例库

- **本地编译测试必须包含新检查：**
  - `scripts/check_ci.py --part python` 增跑 `tests/architecture/`（分层、残留、命名合规、后端注册表）、`tests/provider/`（契约、引导、Grok 官方授权与传输、受控席指令去重 `test_acp_guarded_prompt.py`）、`tests/fusion/`（含 `test_observer_wiring.py`、`test_budget_handoff.py`、`test_identity_affinity.py`、`test_permission_passthrough.py`、`test_detail_protocol.py`）、`tests/persistence/`（含 `test_job_store_schema.py`）、`tests/error/`；
  - 按 F8、F11、F12、F14 删除锁定围栏的测试与断言（清单见 §5.10、§5.11、§5.13、§5.16），并在 `tests/test_fusion_detail_flow.py`、`tests/test_fusion_contract_dispatch.py` 等现有文件里补正向用例；
  - `--part frontend` 增跑词表完整性、前端写死文案检查和本地路径链接的渲染回归；
  - `--part windows` 增跑进程级重开、错误日志和对话文件链接的整机用例；
  - `scripts/smoke_release.py` 在安装包目录上跑残留检查。
- **测试原则：** 测试只验证功能行为。不写只为锁定围栏、拒绝路径或人为上限的测试；现有这类测试按上面的清单直接删除，不改写。
- **用例库：** 新增 `tests/catalog.json`，把需求编号（本文 §5 的 F、P、E、LZ、I、U、R、D，以及现有功能按模块的编号）对应到具体用例。由 `check_ci.py` 校验：每个需求至少有一个用例，列出的用例都存在。第 0 阶段先把该基线盘点统计的 470 个测试及检查脚本（见 `docs/wittyharness-fusion-impact-assessment.md:28, 62`，含 `desktop/frontend/check/` 前端检查脚本；不能直接由文件数推断用例数或覆盖率）按模块录入，列出没有覆盖的功能，并在相应阶段补齐。

## 7. 实施顺序（依赖关系）

| 阶段 | 内容 | 为什么放在这里 | 出口条件 |
|---|---|---|---|
| 0 安全网 | 迁移清单接入检查（`target.py` 已同步旧描述并登记第四、五版新增文件，此后以它为准）；残留检查、分层检查、命名检查（先登记现有违例，之后只许减少；残留检查覆盖 `core`、`desktop`、`workspace`、`tests`、`evals`、`sandbox`、`scripts`、`dev-tool`）；持久化读写对称测试框架；工单库结构版本框架（§8.1：只建版本号与迁移入口，不加表）；按原会话结构造的合成夹具（不含真实内容）；进程级重开测试；打包冒烟；用例库初版；全部接入 `check_ci.py` | 后面每一步都靠这些检查判断有没有改坏 | 检查能跑；L1 检查记录夹具按预期失败；空库与 0.4.0 结构的库都能打开并标为第 1 版 |
| 1 错误、日志、错误码 | `core/error/`、`codes.json` 与生成文档、返回结构、日志轮转、Electron 日志写入、`error.*` 词表；先只新增，不迁移调用方 | 后续每批修改直接按新契约报错，迁移过程中也能查日志 | 单元测试通过；日志文件名、换块、保留期都已验证 |
| 2 自举修复 | F1–F7；F6 含结构化协议、同次纠错、与 Main 一致的读取边界、递归查询边界（§5.15）与单项／整轮判定；F14 去门禁（§5.16）；F15 指纹回执（§5.17）；F17 身份工具可选（§5.19）；F12 修复要求 1–6、8、9（Main、自有循环专家、检查席、`ask` 档审批、切档、越界写记录，§5.13）；工单库第 2 版（`delivery_baseline`、`usage_ledger`，§8.1）。从 `core/fusion/summary.py` 拆出 `seat_stream`，直接在最终位置新建 `core/harness/side_stream.py`；F6 经它发请求，并在它的边界把现有 provider 异常转成第 1 阶段的原因码（第 6 阶段删除旧异常后这层转换随之消失） | 用户要求先恢复日常自举（补充说明 §三.3）：旧会话恢复、取证、过度门禁与权限断层先修；在目录移动前用测试把正确行为钉住。F6 依赖第 1 阶段的错误契约与提前拆出的 `side_stream`，第 5 阶段只移动 `summary.py` 的其余部分 | L1 检查记录夹具转绿；读写对称测试全绿；F6 假响应协议回归（含递归查询覆盖、清单复用与否定结论）通过，已读证据保留且伪引用不能通过；F14、F15 的正向用例通过、旧门禁测试已删除（V12）；F17 设置里勾选的工具写回身份文件并生效；V11 第 (1)–(5) 项通过 |
| 3 Provider 重排 | P1–P3、P9：纯移动和改名，不改行为；后端清单收进注册表（严格区分运行引擎、来源前缀与记忆／导入显示名三类语义）；所有引用方在同一批改完 | 收敛和错误迁移要在最终位置上做 | 残留为 0；全量测试通过 |
| 4 ACP 收敛与 Grok 迁移 | P4–P8：Factory 改走 ACP，三个外部循环后端共用 `acp/` 与 `acp/guarded.py`，去掉私有属性访问，取到 Factory 窗口，接入 Antigravity，Factory 支持引导（含 Fusion 受控席）；F16：受控席的指令、MCP 规则与工具索引只在首轮或变化时下发（§5.18）；P10：Grok 订阅切到 Grok Build SDK 官方 OAuth，自有循环不变 | 依赖第 3 阶段的结构和注册表；P10 可与 ACP 改造并行 | L3、L4、L6 清零；F16 假 ACP 用例通过；Devin、Factory 真实短回合通过（含 Factory 引导）；Antigravity 假进程用例全绿（真实 agy 未安装则记未验证）；Grok 通过假 SDK 契约，真实接入按 V9 验收 |
| 5 目录重排与原生权限 | R：Fusion、Session、desktop/ui 分组；Fusion 门面；`title`、`summary` 其余部分移出；F8–F11（含 Observer 身份与观测代码分名、工单库第 3 版）；F12 修复要求 7（原生 ACP 席位按 Main 档位裁决，§5.13） | 依赖第 4 阶段：`native/` 的边界、原生席位权限回调与收尾续派都要在 ACP 收敛后定型 | L1、L2、L5 达标；异常退出与预算续派的进程级用例通过；工单库迁到第 3 版且 0.4.0 结构夹具读写正常；V11 第 (6) 项通过；全量测试通过 |
| 5b 身份亲和 | F13（§5.14）：Researcher 身份、目录联动的亲和取值、任务身份、工单／QS／Runner／取证选席、设置页与持久化链；工单库第 4 版（`task_identity`） | 新功能，与目录重排、权限改动分开提交，便于单独回退；依赖第 5 阶段 `routing/`、`check/`、`catalog/` 子包落位 | `test_identity_affinity.py` 全绿；V8 身份亲和回存核对；全量测试通过 |
| 6 错误迁移完成 | E：旧错误类全部删除，抛出端与捕获端同批切换 | 文件都已在最终位置，每处只改一次 | 仓库里没有旧错误类 |
| 7 本地化 | LZ：界面文案全部进词表，补齐两份词表，加写死文案检查 | 错误文案在第 1 阶段已进词表，这一步完成其余文案 | 两份词表完整；检查为 0 违例；中英界面实看 |
| 8 身份与显示 | I、U（含 U1 对话文件路径自动链接、U2 专家龙头像） | 依赖第 6、7 阶段：显示要按新的错误、来源字段和词表来 | 界面实看；旧存档兼容；普通路径能点开，已有链接与媒体行为不变；U2 通过 V6 的源帧与合成屏幕像素、跨帧及减少动态验收 |
| 9 文档与设计 | D | 代码定型后再写 | 文档里没有过期路径；设计 HTML 重建并核对 |
| 10 总验收 | §9 全部 | 在同一个候选版本上一次核对 | §9 每项都有证据 |

**迁移不留残留：** 不留转发模块、别名模块，也不写 `try: import 旧路径`。每批移动在一次提交里改完全部引用方，包括测试、评测、受版本控制的 sandbox 脚本、文档、打包配置。残留检查同时跑在源码树和安装包目录上。客户端以 exe 启动：新版本装进新目录，要实际验证新装的 exe 能启动、能打开旧会话。

## 8. 这类缺陷（持久化读写不对称）的完整验证

1. 列出所有写入/读取配对：Fusion 账本（专家、分配、指标、误路由）、策略（含兼容 `0.4.0` 回读的 `maxCalls: 0`、`maxTokens: 0` 哨兵与 `affinities` 身份亲和映射）、设置文件的 `fusion_affinities`、冻结计划与验证用例、SQLite 工单库全量 11 张旧表（`core/fusion/job_store.py:31–77`：`plans`、`members`、`tasks`、`order_seats`、`order_choices`、`check_seats`、`dispatch`、`delivery_bindings`、`delivery_writes`、`results`、`contract_receipts`，完整覆盖派发阶段、专家会话绑定、写入凭据、正式结果与契约回执）及 §8.1 的第 2–4 版新表、保留团队、会话存档的 save/load、归档清单、Drive、专家目录（含 Researcher 与用户新增身份）、参考数据缓存、标题尝试标记、计划状态。
2. 每一对都通过**真实写入接口**生成写入端能产生的所有状态，例如让检查席选中 L1、换主模型让 L1 记录退役、配置身份亲和与专属锁定、暂停团队后写回任务、登记 `claimed`／`started` 派发绑定与交付写入凭据及契约回执、写出派发基线指纹、交接、收尾用量、用户上限、事后观察与观测报告。断言能读回，且读写往返结果一致。
3. 断言读取端接受的取值集合与写入端完全相同（共用同一个定义），以后再加角色或席位，不会只改一边。
4. 故意破坏字段：要报出精确的原因码，原字节不变。
5. 进程级验证：用假后端跑出 L1 检查工单，完全退出，新进程打开并续发，第二条只发一次，不重新派工。
6. 原个案与跨版本副本：用最终构建在内存里只读恢复原存档，必须通过，且原文件哈希和修改时间不变；再用安装版 exe 在隔离资料目录里打开存档只读副本（原字节不变），并另用独立一次性副本分别验证跨版本续写与回读（见 V8）。

### 8.1 工单库（SQLite）的结构版本与迁移（第五版新增，第六版按阶段分版本）

**现状。** `core/fusion/job_store.py:30–82` 只用 `CREATE TABLE IF NOT EXISTS` 建 11 张表和两个触发器，没有 `PRAGMA user_version`，也没有迁移；旧库遇到新结构不会升级。

**设计（尚未实施）。**

1. **版本号与迁移入口。** 用 `PRAGMA user_version` 记录结构版本：`0.4.0` 的库是 0，视为第 1 版（上面 11 张表）。`JobStore.__init__` 在一个 `BEGIN IMMEDIATE` 事务里读版本、按顺序执行迁移、写回版本；迁移失败整体回滚，报 `fusion.store.migration_failed`（507），原库不变。比本程序更新的库照常读写：各版只做加法，与 0.4.0 读写新库同理。迁移定义放在新文件 `core/fusion/task/job_schema.py`；第 0 阶段只建版本号与迁移入口。
2. **按阶段分版本。** 第 2 版（第 2 阶段）：`delivery_baseline`、`usage_ledger`；第 3 版（第 5 阶段）：`user_limits`、`handoffs`、`observations`、`watch_reports`；第 4 版（第 5b 阶段）：`task_identity`。每一版只在前一版之上追加，开发中途产生的库按顺序迁移。
3. **只做加法，旧版照常读写。** 各版只新增表，不改 11 张旧表的列、约束和取值范围：`tasks.state`、`dispatch.phase`、正式结果的 `outcome` 都不加新值；新原因码写在正式结果已有的原因字段里；交接、用量分列、基线指纹等新数据写进新表，不往 `results.facts` 里加键。`0.4.0` 不认识 `user_version` 和新表，照常读写旧表；新版读到 `0.4.0` 后来写入、在新表里没有记录的任务，按默认值处理（身份 Coder、没有交接、没有用户上限、用量只有总数；没有基线指纹的任务按 F15 之前的规则只认编辑工具的回执）。
4. **新表。**

| 版本 | 表 | 主键与外键 | 主要列 | 用途 |
|---|---|---|---|---|
| 2 | `delivery_baseline` | `(task, generation, path)` → `dispatch(task, generation)` | `sha256 TEXT`（派发前的内容指纹；文件不存在为空） | F15 交付回执的基线 |
| 2 | `usage_ledger` | `(task, run_turn, kind)`，`kind IN ('round','wrapup')`，→ `results(task, run_turn)` | `steps`、`seconds`、`tokens INTEGER`、`tokens_known INTEGER NOT NULL`、`approval_seconds INTEGER NOT NULL DEFAULT 0` | 每轮与收尾分列记账，续派次数按同一 task 的轮数统计；F12 审批等待单列 |
| 3 | `user_limits` | `plan` → `plans(id)` | `limits TEXT NOT NULL`（JSON：tokens、steps、seconds、continuations，任选）、`quote TEXT NOT NULL`（用户原话）、`user_turn TEXT NOT NULL` | F11 规则 2 的显式上限与来源 |
| 3 | `handoffs` | `(task, run_turn)` → `results(task, run_turn)` | `completed`、`remaining`、`evidence`（JSON）、`next TEXT NOT NULL`、`need_steps INTEGER`、`reason TEXT NOT NULL`（`budget.*`）、`confirmed INTEGER NOT NULL`（专家交接为 1，主机截断回退为 0） | F11 交接 |
| 3 | `observations` | `(task, generation, call, path)` → `dispatch(task, generation)` | `before TEXT`、`after TEXT NOT NULL`、`ref TEXT NOT NULL`（Drive 指针） | F10／F11 事后观察，永远不算完成证明 |
| 3 | `watch_reports` | `(task, run_turn, kind)`，`kind IN ('repeat','stuck')`，→ `results(task, run_turn)` | `ref TEXT NOT NULL`（Drive 报告） | F8 暂停原因 |
| 4 | `task_identity` | `task` → `tasks(id)` | `identity TEXT NOT NULL`（专家目录 stable id）、`version INTEGER NOT NULL`（冻结时的目录版本） | F13 任务身份 |

`delivery_baseline`、`usage_ledger`、`handoffs`、`watch_reports` 与 `results` 一样加禁止更新、删除的触发器。

5. **读写对称与跨版本。** 每张新表都经真实写入接口写出所有状态并读回（§8 第 2–4 条）。`tests/persistence/test_job_store_schema.py` 覆盖：空库建到最新版；`0.4.0` 结构的合成库逐版迁移，11 张旧表的行不变；迁移中途失败回滚；新版写过的库交给 `0.4.0` 源码的读写代码（作为夹具）照常工作，新版再读回 `0.4.0` 后来写入的任务时取默认值。V8 用安装版 `0.4.0` 实测。

## 9. 总验收

| 编号 | 内容 | 判定 |
|---|---|---|
| V1 | ruff；分层 L1–L7；残留；命名合规；前端类型检查；写死文案检查 | 0 违例 |
| V2 | 契约测试（含引导）跑遍 chatgpt、api、grok、devin、factory、antigravity；Grok 另按 §3.8 跑设备码授权与订阅传输的假端用例 | 契约全部通过；Grok 无外部 Agent 接管工具、无 API Key 计费回退 |
| V3 | §8 与 §8.1 的持久化对称全集（含工单库结构迁移） | 全部通过 |
| V4 | 进程级重开续发；异常退出后按证据对账（冻结计划和 V1.2 工单各一例）；单轮步数／时间用尽后的收尾与续派；显式累计上限（含 Token 上限）用尽后的收尾与停止 | 重开续发只发一次、不重派；异常退出不重发，计划不卡在 409；先打断，再发一次强制 `budget_handoff` 的收尾请求，最多 600 秒，失败留检查点；未触发刹车时续派回到同一 task id 的同一专家和会话，按新一轮应用单轮额度；用户累计上限、用户停止、Observer 报告或连续两轮没有进展时不自动续派 |
| V5 | 原个案只读恢复和安装版打开副本（2026-12-17 用户裁定：问题已修复，合成个案通过即判定通过） | 恢复通过，原存档不变 |
| V6 | 隔离窗口实看并截图：中英两种界面语言；Factory 窗口数字；Plan 徽标只在 Plan 来源出现；错误显示码和文案；恢复失败后 Fusion 标记仍在；引导按钮按后端能力显示，引导失败的提示没有「。。」；Antigravity 设置页；Fusion 设置页 L2 候选行的身份选择（列出专家目录全部身份，含 Researcher 与用户新增身份）与「仅限该身份」开关；专家审批卡在 Main 界面出现；工单卡片的续派次数、累计用量（收尾单列）和最近一份交接；U1 普通路径、原有链接和 URL 在同段显示；U2 在托管 Electron 连续新建专家／切换状态，同时比较源帧与异常、正常头像的合成屏幕像素 | 截图核对；实点 U1 的新旧链接，文件目标与行号正确，原有链接与媒体无回归；U2 龙身完整，动态状态跨帧有变化，减少动态时完整首帧静止，不以元素存在或蓝条闪动代替像素验收 |
| V7 | 打包、安装、启动 exe；人为制造错误，检查 `logs\error.YYYYMMDD.N.log` 的换块和保留；在安装包上跑残留检查 | 日志可按原因码查到且已脱敏；没有残留 |
| V8 | 已安装的 0.4.0 与新版跨版本互读（只读检查、独立续写副本、身份亲和回存、工单库） | （1）**只读检查**：新版与已安装 0.4.0 分别在隔离资料目录只读打开兼容存档副本，恢复通过且原文件字节与修改时间不变（0.4.0 本来就读不出 L1 检查记录，如实记录）；（2）**独立续写副本互读**：0.4.0 写 → 新版读并续写（写出 `maxCalls: 0` 兼容哨兵与可选 `affinities`）→ 已安装 0.4.0 回读成功且业务状态一致（“原字节不变”不套用于已续写副本）；（3）**身份亲和回存**：0.4.0 续写过的会话、以及 0.4.0 改存过的 `settings.json`（`profile.py:697` 按已知字段 `asdict` 写回）回到新版时 `affinities`／`fusion_affinities` 已丢失，新版按无亲和选席、设置页显示为未设置，如实记录；（4）**工单库**：0.4.0 创建的库被新版迁到当前版本（第 5 版）后，0.4.0 仍能读写；0.4.0 后来写入的任务在新版里按默认值显示 |
| V9 | 已约定的五组真实模型矩阵（A 组按用户 2026-12-17 改为三席全用 DeepSeek Flash；Grok 按 §3.8 验设备码 OAuth 订阅接入后的普通会话与 Fusion 工单）；Factory 和 Devin 经 ACP 的短回合（含窗口、受控席和回合中途引导一次）；Antigravity 真实短回合（本机装有 agy 才跑，否则记未验证；记录 agy 自行放行、未发许可请求的操作） | 逐格有回执；沿用 1 亿 Token 累计总账，有未结请求就停；Grok 计入订阅额度且跑在 WittyHarness 和 Fusion 自有循环，不用 API Key 或 SDK Agent 替代 |
| V10 | 分别运行 `scripts/check_ci.py --clean --part all` 与 `scripts/check_ci.py --clean --part windows`；校验 `tests/catalog.json` | 两条命令各自留存全绿结果（`--part all` 默认排除整机窗口用例，必须单独跑 `windows` 分组）；`tests/catalog.json` 没有缺用例的需求 |
| V11 | F12 的未来验收，在托管隔离目录内、用本地 bare remote：（1）Main 在用户明确授权、执行意图且 `full` 下的普通 `git push` 与托管测试；（2）`full` 下同一 task 的专家经 shell 运行测试，并经编辑工具、shell 和脚本子孙进程写入 task 路径内外的文件；（3）`ask`／`code` 下专家的审批卡出现在 Main 界面，等待期间单轮时间不流逝；专家选 `proceed_always` 只对它自己生效，另一个专家照常询问，Main 已有的会话授权对专家生效；（4）中途切换 Main 档位后，专家的下一次调用按新档位裁决；（5）`~runner` 能跑验收命令；问答／计划意图与 Plan 模式下专家不获得执行授权；（6）Devin、Factory、Antigravity 假进程席位的许可请求（含原生工具）按 Main 档位裁决，`full` 下全部放行。仓库、remote、脚本和所有临时文件均用本次测试工作区，不触及真实远端、用户仓库或用户 Git 设置 | 核对 bare remote 的目标 ref／SHA 与本地待推送提交一致，不以命令已提交或文字回执代替推送结果；`full` 下测试与写入均生效，编辑工具写到 task 路径外的文件出现在正式结果的越界写清单里，shell、脚本和子进程的写入列为未归属观察，均不暂停、不判失败；审批等待不计入单轮时间；`proceed_always` 不跨专家；切档立即生效；非 `full` 不提权，问答／计划意图不获得执行授权。第 (1)–(5) 项随第 2 阶段、第 (6) 项随第 5 阶段验收。2026-12-19 已在候选 `5f8f50e0` 上验收通过 |
| V12 | F14、F15 的未来验收：讨论态不调 `get_detail` 正常结束且不标 `unverified`；未取证、未 preview 直接 `plan_init` 成功绑定，并按 $H \ge T$ 判定复杂度；计划不带任何 `source`／行号字段；Complex 计划经工单完成实施；shell 与脚本生成的 outputs 拿到 `contract_receipts`，下游按依赖放行 | 删除旧门禁测试后，正向用例全绿；不新增锁定拒绝路径的测试。2026-12-19 已在候选 `5f8f50e0` 上验收通过 |
| V13 | F16、F17 的未来验收：假 ACP 进程上，受控席第二轮的 `session/prompt` 不含未变的指令段与工具索引，改一处 `AGENTS.md` 只补该段，`session/load` 恢复后不重发，Factory 受控席两轮只起一次进程；V9 真机对比首轮与后续轮次的输入 Token。设置页勾选身份工具写回 `tools:`，All 下各类工具可用，改内置身份后新专家按新工具运行 | 用例全绿；V6 截图核对下拉框；Token 对比如实记录。2026-12-19 已在候选 `5f8f50e0` 上验收通过；V9.10 的真机对比沿用上一候选（E 组按用户豁免）|
没跑的写“未验证”，不能用其他组的结果抵扣。

## 10. 覆盖核对表（本轮之前提出的所有问题）

| 问题 | 计划项 |
|---|---|
| 原会话恢复失败（L1 检查记录被拒） | F1、F2、V3–V5 |
| `_retain_task` 丢 `enabled=False` | F3 |
| 恢复失败无日志、无原因码，桌面只回文字 | F7、§4 |
| DEAD 状态丢 Fusion 标记；`_include_linked` 置 `fusion=False` | F4、F5 |
| 取证席失败（漏捕异常、代码围栏、点开头与无后缀路径被拒、JSON 协议异常跳出、单文件搜索无法核实否定结论）、已读证据保留与单项／整轮判定；讨论与计划的前置门禁改为按需（F14） | F6（含假响应协议回归）、§5.15、第 2 阶段 |
| 取证要支持整目录递归查询，但不能每次都全扫项目 | F6、§5.15 |
| `side_stream` 晚于 F6 才产生的阶段依赖倒置 | §7 第 2 阶段 |
| Plan 徽标、提问卡、交接分割线、PDF 提示、导入向导等显示错误 | U、LZ |
| 对话正文的纯文本文件路径不能点击；自动识别不能与已有链接冲突 | U1、§5.12、V6 |
| 个别专家头像龙身空白、仅左上蓝条闪动，后续头像正常（尚未复现） | U2、第 8 阶段、V6 |
| L1 检查工单的龙头像造型（`dragonIdentity` 不认 `"main"`） | F2 |
| 日志器名 `desktop.chatgpt`、回执里出现 `ChatGPTError` 类名 | U、E |
| API 流内错误码撞上登录文案 | §4.3、E |
| `ChatGPTError` 被当成万能错误；本地存储、原生席错误混用 | §4.1、E |
| 引擎身份 `chatgpt` 与供应商混用及漏掉的消费者 | I |
| Factory 拿不到上下文窗口 | P5 |
| Factory 协议版本落后、接入方式 | P4、P6 |
| provider 下 Factory、Grok 平铺，`openai/` 混放 API Key 路线 | P1、P3 |
| 各后端同职责命名不一 | §3.3、V2 |
| Antigravity 接入（本轮新增需求）与合规约束 | P7、§1 第 10 条、§3.6、V2、V9 |
| Factory 当前适配固定拒绝引导（协议文档、历史握手与 V9 真机同回合引导分开核验）；提示出现「。。」；不支持引导时仍显示引导 | P8、§1 第 11 条、U、LZ、V2、V6、V9 |
| 后端／引擎多套名单分散不一致（严格区分会话运行引擎、来源前缀与记忆／导入显示名） | P9、§3.7、V1 |
| Grok 订阅沿用已授权的设备码 OAuth（2026-12-17 去掉 Grok Build SDK 方案），保留 WittyHarness 和 Fusion 循环 | P10、§3.8、§7、V2、V9 |
| Fusion 绕过 provider、私有属性访问、两套会话实现 | P4、L1、L6 |
| Fusion 权限：`full` 下额外拒绝 Main 常规 `git push`／测试；专家与 `~runner` shell 被锁成只读；`ask` 档清空写授权；原生 ACP 席位权限脱节；“中途切档不同步”的原诊断不准确；没有 OS 沙箱时不设写入围栏；`proceed_always` 不上浮；审批等待不计时 | F12、§1 第 12 条、§3.6、§5.13、第 5 阶段、V11 |
| L2 无法按身份绑定 Coder／QualitySampler／Researcher 等模型；需要专属锁定、用户新增身份联动、QS 的厂商与亲和顺序，且不改 AA Index 效用公式 | F13、§5.14、第 5b 阶段、§8、V6、V8、V10 |
| Observer 身份与观测代码同名 | F8、§5.10、§3.4 |
| 讨论态未取证或诚实报告未决时被标 `unverified`；一个问题两次未决后本轮不能 `plan_init` 的死锁 | F14、§5.16、V12 |
| `plan_init` 强制 `source` 行号命中、强制先 preview 与取证就绪、引文改动整批作废（补充说明 §二.1、§二.2）；`source` 与行号整体删除，`plan_init` 在 Complex 下必需 | F14、§5.16、第 2 阶段、V12 |
| 交付回执只认 `create_file`／`edit_file`，shell 与脚本产出的文件拿不到回执（补充说明 §二.5） | F15、§5.17、§8.1、V12 |
| 补充说明的设计红线 | 文首“设计红线” |
| 补充说明的落地顺序（先 F1、F6、F12、去门禁） | §7 第 2 阶段 |
| 补充说明中未采纳的两项：`proceed_always` 上浮共享、沙箱前的硬写入边界（用户确认）；“切档同步子会话档位”经核实不需要 | §5.13 |
| 仓库里未接入的 OS 沙箱原型 `desktop/sandbox/` 与接入前提（用户已定先不接） | §1 第 12 条、§5.13 |
| 放行全部围栏：只按工具级询问，`full` 下给所有权限；原生工具也按档位放行；Simple 计划下 Main 直接编辑不受文件清单限制 | F12、§5.13 |
| 锁定围栏或拒绝路径的测试（含死锁相关）直接删除，不改写、不新增 | §6、§5.10、§5.11、§5.13、§5.16 |
| 工单库“更高版本不写入”的自设保护 | §8.1（已删除） |
| `files`、`relations`、`acceptance` 计算链保留；`relations` 从文件头 import 粗算，不要行号；公式实测后再调 | F14、§5.16、设计红线 3 |
| Simple 计划下 Main 用编辑工具改文件前也先 `plan_init` | F14、§5.13 修复要求 2 |
| 原生受控席每轮重发整份指令（含 `AGENTS.md`）、MCP 规则与工具索引；Factory 受控席每轮新起进程、重放全部历史 | F16、§5.18、第 4 阶段、V13、V9 |
| 身份工具只能在 Markdown 里手写且受工作类型上限约束；要下拉框与 All | F17、§5.19、第 2 阶段、V13、V6 |
| Fusion 受控原生席位不取引导，回合中途的引导被退回 | P8、第 4 阶段、V2、V9 |
| 工单库没有结构版本与迁移 | §8.1、第 0／5／5b 阶段、V3、V8 |
| 0.4.0 回存丢失身份亲和 | V8 |
| Fusion、Session、desktop/ui 平铺 | R |
| `title`、`summary`、`backends` 放错位置 | §3.4、R |
| 循环 import | F9、L5 |
| 两个未接入的模块 | F8、F10、§5.9、§5.10 |
| 异常退出后 V1.2 工单有未确认的 `claimed`／`started` 在途批次时计划停在 409 | F10、§5.9、V4 |
| 预算用完：没有专家交接、重算按固定句子估、时间和 Token 用完不能续、原生席位不能续、Main 不会自己续派 | F11、§5.11、V4 |
| Observer 开关未读取，`Watch` 报告到暂停原因（及复用既有 `U08` 映射）的生产链路未接通，文档写成已上线 | F8、§5.10 |
| 内置硬停（每阶段最多尝试 3 次、返工 2 次），时间用完记取消 | F11 规则 4、§5.11 |
| 从未生效的调用次数与 Token 上限（移除运行时与界面预算条，落盘保留 `maxCalls: 0` 兼容哨兵供 `0.4.0` 回读） | F11 规则 6、§8、V8 |
| 收尾要先打断专家，强制交接工具，最多 600 秒，且不挤占预算 | F11 规则 3、缺口 7、V4 |
| 手填最大步数被当作整个任务的累计上限 | F11 规则 1、缺口 6、V4 |
| 设计 HTML 缺陷、说明文档过期 | §2、D |
| 没有本地错误日志、没有错误码定义文件 | §4、E |
| 界面本地化不完整（大量写死中文文案） | §1 第 4 条、LZ |
| 本地测试缺少这些检查、没有用例库（V10 须分别跑 `--part all` 与 `--part windows`） | §6、V10 |
| 迁移残留（含 `factory_guard.py` 里写死的旧模块路径；扫描覆盖 tests、evals、sandbox、scripts、dev-tool） | §3.1、§7、R、V7 |
| 安装版 exe、旧版兼容（只读字节不变与续写副本互读分开）、真实模型矩阵 | V7–V9 |
| 上一份评估“不放宽拒绝条件”的错误约束 | §8 第 4 条（以本文为准） |
| 独立审查核实的 9 项现状与验收偏差（`Policy.maxCalls` 哨兵、V10 `windows` 分组、F10/F11 账本与 `authorize.verify` 边界、静态导入投影、`JobStore` 全量 11 表、`build_release.py` 排除规则等） | §1、§3、§5.9–§5.11、§6、§7、§8、V8、V10 |

## 11. 工作量（估算，不是承诺）

单位为工程日，不含真实模型的等待时间。第四版以前的估算（38–58 日）不含 P10、U1、U2、F6 扩展、F12、F13；第五版一并折算，并计入 §8.1 与 Observer 身份整理；第六版再计入 F14、F15，并把 F12 的 Main／自有循环部分从第 5 阶段移到第 2 阶段；第七版把围栏测试由改写改为删除，并删除计划阶段的来源与行号，第 2 阶段略降；第八版计入 F16、F17、受控席引导与 `relations` 粗算。

| 阶段 | 原估算 | 第八版 | 增加或移动的内容 |
|---|---|---|---|
| 0 安全网 | 2–3 | 3–4 | 工单库版本框架；残留检查扩到 tests、evals、sandbox、scripts、dev-tool |
| 1 错误、日志、错误码 | 2–3 | 2–3 | — |
| 2 自举修复 | 1–2 | 10–16 | F6 结构化协议、同次纠错、读取边界、递归查询与覆盖账本；提前拆出 `side_stream`；F14 去门禁与删除围栏测试；F15 指纹回执；F17 身份工具设置；`relations` 从文件头粗算；F12 的 Main／自有循环部分与审批计时；工单库第 2 版 |
| 3 Provider 重排 | 3–4 | 3–4 | — |
| 4 ACP 收敛与 Grok 迁移 | 5–7 | 11–16 | P10 Grok 订阅授权、传输与假端（2026-12-17 起沿用设备码 OAuth）；F16 受控席指令去重与 Factory 持久会话；受控席引导 |
| 5 目录重排与原生权限 | 12–16 | 14–19 | F12 原生 ACP 部分、工单库第 3 版、Observer 身份与观测代码分名 |
| 5b 身份亲和 | — | 4–6 | F13：Researcher 身份、目录联动、四步 QS 选席、设置页与持久化链、工单库第 4 版 |
| 6 错误迁移完成 | 3–5 | 3–5 | — |
| 7 本地化 | 5–8 | 5–8 | — |
| 8 身份与显示 | 2–4 | 5–8 | U1 路径链接、U2 合成像素排查与验收 |
| 9 文档与设计 | 1–2 | 1–2 | — |
| 10 总验收 | 2–4 | 3–5 | V8 第 (3)(4) 项、V11–V13 |
| 合计 | 38–58 | 64–96 | |

最大的不确定项是 P10（依赖 Grok Build SDK 的实际接口，2026-12-17 已去掉该方案）和 U2（尚未复现）。F12 按“沙箱接入前不设写入围栏”估算；把 `desktop/sandbox/` 接成写入边界属于另一项工作（前提见 §5.13），不在本表内。
