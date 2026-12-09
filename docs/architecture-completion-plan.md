# 架构迁移收尾：完整修复计划与验证方案（第三版）

基线：`dev · 9783331`（代码与 `5a5c5dc` 相同），2026-12-10。本文是实施计划，不是实施记录。第三版新增：Antigravity 后端（§1 第 10 条、§3.6、P7）、Factory 引导（§1 第 11 条、P8）、后端注册表（§3.7、P9）、Observer 接入、异常退出的证据对账与预算续派（§5.9–§5.11 的 F8、F10、F11）。它取代前两版，并整合下面三份材料：`docs/wittyharness-fusion-impact-assessment.md`（身份与错误契约）、`docs/provider-fusion-layout-assessment.md`（分层与逐文件分析），以及一份不进库的独立审查。三份材料里的事实仍然有效；凡与本文冲突，以本文为准。

本版补充：Grok 订阅迁移到 Grok Build SDK 的官方授权路线（P10、§3.8），以及对话正文默认识别本地文件路径、不覆盖原有链接（U1、§5.12）。

**目标结构的唯一来源**是 `dev-tool/architecture/target.py`（迁移清单）。`dev-tool/architecture/build.py` 把它和当前代码一起渲染成审阅页 `outputs/architecture/target-architecture/WittyCode_Target_Architecture.html`，页面有目录、文件、每个文件的调用、功能分类、需改写的调用和平铺对比几个视图。重建命令：`.\.venv\Scripts\python.exe dev-tool\architecture\build.py`。后面的残留检查、分层检查和设计 HTML 都从同一份清单读取。

**交付方式：** 一次完整交付。内部按 §7 的依赖顺序分批提交，每批都保持全量测试为绿；最后在同一个安装版 exe 候选上完成 §9 的全部验证才算结项。

## 1. 已确认的事实

1. **原会话的根因（只读核对）。** 存档的 Fusion 账本里有 31 条专家记录，其中 6 条是 L1 检查工单（`role="main"`、`seat="L1"`、`stage="work_order"`；4 条 done、2 条 failed），模型就是 Main 的 Plan 模型。当前代码的 `FusionRegistry.from_json` 拒绝这 6 条记录；只在内存里去掉它们，`from_json` 和 `restore_registry` 都能通过。所以和“主模型不一致”无关，`_retain_task` 丢 `enabled=False` 也不是这次的原因（那个缺陷照样要修）。核对前后，存档的 SHA-256 和修改时间都没变。
2. **Factory 的接入方式。** 现在 WittyCode 用 `droid exec --input-format stream-jsonrpc --output-format stream-jsonrpc` 和 Droid CLI 自己的 JSON-RPC 协议通信，协议版本钉在 `1.221.0`，官方参考已到 `1.406.0`；没有用 SDK。Droid CLI 官方也支持 ACP（`droid exec --output-format acp`，JetBrains、Zed 都用这种方式）。**已决定：Factory 改走 ACP。**
3. **没有应用级本地错误日志。** Python 服务默认把 WARNING 及以上写到 stderr（调试启动改用 DEBUG），Electron 默认不保留该输出；没有写到文件的应用级错误日志处理器。
4. **界面没有走本地化。** 本地化机制已经有：`desktop/localization/<语种>.md` 词表，Python 和前端（`desktop/frontend/src/lib/locale.ts`）读同一份。但 `zh-CN.md` 只有 21 行；前端 91 个文件里约 1480 行写死了中文，Python 184 个文件里约 1400 行非注释中文，其中大量是用户可见的文案。这是功能缺陷。
5. **本地测试入口**是 `scripts/check_ci.py`（与 CI 对齐：前端构建与检查、ruff、Python 全量、`--part windows` 整机），发布预检是 `scripts/smoke_release.py`。目前没有任何检查覆盖分层、残留、命名合规和持久化读写对称，也没有“需求到用例”的用例库。
6. **打包。** `scripts/build_release.py` 把 `core`、`desktop`、`workspace`、`config` 整棵树复制进安装包，新版本装进新的 `app-<版本>` 目录。持久化数据里不存 Python 模块路径，移动文件不影响旧存档。已发现一处现成的残留：`core/fusion/factory_guard.py` 写死了旧模块路径 `desktop.core.fusion.acp_server`。
7. **平铺不只发生在 Fusion。** 按目录直接包含的源文件数：`core/fusion` 85、`core/session` 71、`desktop/ui` 58（其中 Electron 宿主的 TS 文件和 Python 服务文件混在一起）。
8. **两个只有测试在引用的模块**（详见 §5.9）：`checkpoint_evidence.py` 在生产路径里没有替代实现；`observer.py` 报告的 5 类事实里，3 类已由执行层拦截，另 2 类没有替代。两者都是写好了、但没有接进生产的功能。
9. **说明文档已过期。** `docs/project.md` 有 10 处路径已不存在，`docs/knowledge.md` 30 处，`docs/newgate-architecture-check.md` 11 处。
10. **Antigravity 的接入方式。** [Google 官方 ACP 指南](https://antigravity.google/docs/ide/extensions/acp/)记载：`agy acp` 通过 stdio JSON-RPC 提供服务，支持新建、加载、恢复、列出和关闭会话；未登录返回 `-32000 Authentication required`，可用 `agy acp --login`，也支持 `GEMINI_API_KEY`。Gemini 对所有 ACP 客户端可用，第三方模型只向指南列出的客户端开放，WittyCode 不在该名单内。[官方条款](https://antigravity.google/terms/)允许未修改的 Antigravity 运行时通过受支持的接口对接第三方客户端、工具或子代理，也允许 CLI 无头运行；不允许把凭据拿到运行时之外使用、绕过运行时、用它代理裸推理或汇集个人额度。**已决定：Antigravity 经 ACP 接入，作为第 6 个后端，目录 `core/provider/antigravity/`，协议复用 `acp/`。** 这条接入方案尚未用 WittyCode 实机验证。
11. **Factory 的现有适配会拒绝引导。** `core/provider/factory_session.py:560` 的 `steer()` 无论什么情况都返回拒绝（“Factory CLI 的当前适配暂不确认引导回显，请使用排队。”）。这段代码随 newgate 合入（`0a81d6e`），没有对应的测试。这不是 CLI 不具备引导能力的证据；协议参考与握手记录如下：
    - [Factory 的 stream-jsonrpc 1.406.0 协议参考](https://docs.factory.com/droid-exec/stream-jsonrpc-reference.md)列出 `droid.add_user_message` 的 `queuePlacement: "end_of_loop"`，以及 `queued_messages_changed`、`queued_message_handed_back`、`queued_messages_discarded` 三个对账通知。仓库钉的 1.221.0 没用到这些。
    - 上一次 ACP 握手记录中，Droid CLI 1.21.1 的 `initialize` 声明了 `_meta.factory.promptWhileRunning`、`messageRetraction`、`modelsList`，以及 `sessionCapabilities` 的 list、resume、close、fork。该记录只覆盖握手，没有建会话或调用模型。
    - Devin 声明的是 `cognition.ai/midTurnPrompts`，现有假端测试覆盖同一回合的引导；上面的 Antigravity 官方指南明确写明回合中途发送 prompt 会引导当前回合。
    - 结论：三者都有 ACP 引导的文档或能力声明依据；Factory 和 Antigravity 在 WittyCode 中的端到端行为待相应验收。另有两处显示问题：引导失败的提示里出现「。。」；后端不支持引导时，输入框仍提示「Ctrl+Enter 引导」。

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

审阅页的“调用与规则”视图，列出了把现有调用原样投影到目标结构后仍违反规则的调用：L1 共 7 处，L2 34 处，L3 2 处，L4 6 处，指向被删文件的 1 处。这些就是迁移中必须改写的调用。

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
- Fusion 的受控原生执行（原 `fusion/acp.py`）改成通用的 `acp/guarded.py`，Devin、Factory、Antigravity 各用自己的 `guarded.py` 提供配置；不再访问 `engine._client_factory`。
- Antigravity 的薄兼容只放它和其他 ACP 后端的差异，见 §3.6。合规约束（§1 第 10 条）是这个后端的实现要求，写进代码评审和检查。
- 引导（回合中途发消息）由 `acp/turn.py` 统一实现：回合进行中再发一个 `session/prompt`，并入当前回合。是否打开由各后端的 `<Backend>SessionProfile` 按 `initialize` 的声明判断，不再按后端写死（P8）。
- Factory 现有的 `FactoryClient`、`factory_history.py` 删除，`factory_session.py`、`factory_engine.py` 改写成建在 `acp/` 之上的薄配置。`factory/index.py` 是不启动 CLI 就能列出会话的本地索引；ACP 已声明 `sessionCapabilities.list`，第 4 阶段比较两者列出的内容和启动开销后，决定是否删除。
- `protection.py` 移到 `core/protection.py`（插件连接器也在用）；`acp/side_policy.py` 移到 `core/session/side_policy.py`（所有引擎共用）。
- `api/transport.py` 现在依赖 `grok/account.py`，`grok/account.py` 依赖 `api/models.py` 的 `ApiModelSpec`（L3）。改为经中立的 `ModelInfo` 和 `route` 交换数据。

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
- 移出 Fusion 的有三个：`title.py` → `core/harness/title.py`，`summary.py` → `core/harness/native_summary.py` 和新的 `core/harness/side_stream.py`，`backends.py` → `core/provider/sources.py`；
- `native/` 只留 Fusion 自己的部分：`tool_bridge.py`、`guard.py`、`seat.py`；
- 新增 `task/types.py`，用来拆掉 `protocol` 和 `task_*` 之间的循环 import。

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
| 引导 | 官方文档写明“回合进行中发送的 prompt 会引导这一回合，不另开新回合”，所以走 `acp/turn.py` 的通用引导。是否打开，以 `initialize` 的实际声明为准（P8）。 |
| 权限 | 保留原生工具。收到 ACP 许可请求时，按 `policy.py` 的档位和 Fusion 席位的写入范围给出 Allow 或 Deny。官方指南说明，Antigravity 自己已允许或拒绝的操作不会再询问；不能把许可回调当作覆盖所有工具调用的保证。受控席验收须覆盖不弹权限请求的情形，证明只读和写入范围仍生效。 |
| MCP 与角色 | 会话挂 WittyCode 的 Fusion MCP 和共享记忆 MCP。席位职责和“优先用 WittyCode 工具”的规则随会话首包下发，不往用户的 Antigravity 配置目录写角色文件。`--agent` 只在能指向 WittyCode 自己目录里的文件时才用，第 4 阶段确认。 |
| Fusion 席位 | Antigravity 的模型进入 L1、L2、L3 和检查席的候选池，由现有选席逻辑按参考数据挑选，不给某个席位写死某个模型。检查席强制只读。 |
| 合规 | 不在启动参数里传凭据，不由 WittyCode 主动注入凭据；`agy` 可按官方方式使用用户已设置的 `GEMINI_API_KEY`。验证没有读取 Antigravity 的 OAuth 凭据、没有绕过 `agy acp` 直接调用模型、不修改 agy 安装和配置。 |

### 3.7 后端注册表：新增后端只改一处

现在后端清单分散在多处，各写一份：`core/session/identity.py` 的 `ROW_PREFIXES`、`desktop/setting/profile.py` 的 `MEMORY_ENGINES`、`core/memory/learn.py`、`desktop/frontend/src/lib/memory.ts` 和 `lib/models.ts` 里的 `ENGINE_NAMES`、`desktop/frontend/types.ts` 的 `Engine`。这几份已经不一致了，例如 `learn.py` 的清单里没有 Factory。生产代码（含前端模拟数据）里有 45 个文件直接写着 `"devin"`。每加一个后端都要改遍这些地方，漏掉一处就是显示错误或存档错误。

改法：`core/provider/sources.py` 作为唯一的注册表，登记后端 id、模型来源前缀、存档行前缀、显示名的本地化键，以及能力（引导、撤回排队、会话列表）。Python 侧的清单都从它派生，前端经页面启动数据拿到同一份。`tests/architecture/test_backend_registry.py` 检查注册表以外不再出现后端 id 的字面量清单。已有的行前缀 `dv:`、`cg:`、`fy:` 保持不变，Antigravity 新用 `ag:`。

### 3.8 Grok 订阅：迁移到 Grok Build SDK 的官方授权（P10）

- **已确认的方案。** 用户已向 Grok 确认：通过 Grok Build SDK 的官方 OAuth 登录后，模型调用走 **Grok 订阅额度**，可以继续用 **WittyHarness 和 Fusion 自有循环**。登录体验对齐 GPT Plan；会话、上下文、工具执行与权限、Fusion 主代理与专家循环仍由 WittyCode 管理，不交给 Grok Build Agent 或 ACP。
- **落地与兼容。** 将现有 `core/provider/grok.py` 和 `core/provider/api/backend.py` 中的 Grok 订阅接入迁到 `core/provider/grok/`。`auth.py` / `account.py` 管官方登录、取消、过期／续期和登出；`models.py` / `transport.py` 按中立契约接入模型目录、流式输出、工具调用与回传、取消和用量；登录和套餐错误用 `GrokPlanError`。不复用旧共享客户端或非公开代理，不读取其他应用的凭据。根据 SDK 的授权状态提示登录，保留旧会话和模型来源映射。单独配置的 Grok Console API Key 仍走 `api/`，与订阅授权、用量分开；订阅失败不自动转成按 API Key 计费的请求。
- **实现验收。** 假 SDK／传输覆盖授权取消、过期和重登、未订阅、取消推理、工具调用回传、用量与错误归类，以及无 SDK Agent 执行工具、不串到 API Key 的回归。V9 在已有 Grok 矩阵内以用户授权的账号实测迁移后的普通会话与 Fusion 工单，核对用量计入订阅、工具由 WittyHarness 执行、工单由 Fusion 循环收尾。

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
   - F2 `types.ts` 的 `fusionRole` 补上 `"main"`。
   - F3 `_retain_task` 保留 `enabled=False`。
   - F4 恢复失败（DEAD 状态）后 WittyFusion 标记仍然显示；F5 `_include_linked` 不再把头行硬设为 `fusion=False`。
   - F6 取证席：捕获推理错误；回复带代码围栏时能在步数内纠错；用白名单放行非敏感的点开头路径。
   - F7 恢复失败抛带原因码的 `WittyFusionRestoreError`，写错误日志，拒绝时不改存档。
   - F8 Observer 接入（§5.10）；F9 文件级循环 import 清零；F10 异常退出的证据对账（§5.9）；F11 预算续派（§5.11）。
2. **P：Provider**
   - P1 按 §3.2 和 §3.3 移动、拆分、改名；P2 中立的 `ModelInfo` 取代 `ChatGPTModel`；P3 API Key 路线进 `api/`。
   - P4 Factory 改走 ACP；Devin、Factory、Antigravity 共用 `acp/` 和 `acp/guarded.py`；改写 L3、L4 的 8 处调用。
   - P5 Factory 上下文窗口：在 ACP 会话里取（`usage_update` 或会话配置；第 4 阶段探测）。
   - P6 Droid CLI 的 ACP `initialize` 已声明会话列表、恢复、关闭、分叉、回合中途发消息、撤回和模型列表（§1 第 11 条）。第 4 阶段还要实测：受控席依赖的工具限制，用量和上下文窗口的上报，列出的会话内容，引导和撤回的线格式，登录状态能否改用 ACP 的 `auth/status`。结论写进测试。
   - P7 Antigravity 接入：按 §3.6 实现 `antigravity/` 薄兼容、设置面板 `desktop/setting/antigravity_panel.py` 和对应的前端设置页；在注册表里加一条（§3.7）。`tests/fake_agy.py` 假进程覆盖握手、会话、回合、引导、许可请求和 `-32000` 未登录分支；契约、命名、引导用例都跑 antigravity。真实 `agy` 的验收见 V9。
   - P8 Factory 引导：删除 `factory_session.py` 里写死的拒绝。随 P4 改走 ACP 后，用 `acp/turn.py` 的通用引导：回合中途发 `session/prompt`，并入当前回合。`FactorySessionProfile` 按 `_meta.factory.promptWhileRunning` 打开引导，按 `messageRetraction` 支持撤回（线格式第 4 阶段确认）；Devin 按 `cognition.ai/midTurnPrompts` 打开。会话状态对外带 `can_steer`。`tests/fake_factory.py` 改写成 ACP 假进程，并声明这两项能力。用例对照 Devin 现有的“Enter 引导进入同一回合”（`tests/test_app_devin.py`），另加三种情况：引导被拒时文字放回输入框；回合恰好结束时按普通消息发出；不支持引导的后端不提供引导。
   - P9 后端注册表（§3.7）：各处的后端清单改为从 `core/provider/sources.py` 派生，前端经启动数据拿到；`fusion/backends.py` 的移动在这一批完成；加 `tests/architecture/test_backend_registry.py`。
   - P10 Grok 订阅接入迁移（§3.8）：按已确认方案改走 Grok Build SDK 官方 OAuth，使用 Grok 订阅额度，保留 WittyHarness 和 Fusion 循环，不影响 Grok API Key。
3. **E：错误与日志**：§4 全部内容，包括 `codes.json`、文档生成、多语种文案、`error.YYYYMMDD.N.log`，以及 `evals/runner.py`、受版本控制的 `sandbox/mutate_*.py` 里的匹配串。
4. **LZ：本地化**
   - 所有用户可见文案移进词表：前端约 1480 行、Python 约 1400 行写死的中文。`core` 输出稳定的消息键和参数；发给模型的提示词不算界面文案，保持原样。
   - `en-US` 和 `zh-CN` 两份词表都要完整。
   - 加一项检查：生产代码里不再出现写死的用户可见文案，确需保留的列入白名单。
   - 引导结果 `SteerOutcome` 只带原因码和参数（如 `steer.unsupported`、`steer.stopping`、`steer.empty`、`steer.attachment`），提示由词表拼出，不再把后端给的整句塞进模板。
5. **I：引擎身份**：运行时规范化为 `wittyharness`，读旧值兼容；保留 `cg:` 行键、`chatgpt:` 模型前缀和存档目录。补上漏掉的消费者：`desktop/frontend/page/reducer.ts`、`ImportWizard.tsx`、`side_request.py`、`indexed_store.py`、`session_tabs.py`、`desktop/sidebar.py`。
6. **U：显示**：Plan 徽标、提问卡、交接分割线、PDF 提示、导入向导、日志器名称等 11 处显示错误全部改正；只有确认来源是 GPT Plan 才显示 Plan，来源未知就显示未知。另有引导相关的两处：引导失败的提示里出现「。。」（后端给的理由自带句号，`desktop/ui/composer.py:305` 和 `core/session/messages.py:208` 的模板又加一个）；后端不支持引导时，输入框仍提示「Ctrl+Enter 引导」，也仍显示「引导」按钮。改为按会话的 `can_steer` 显示：不支持时不提供引导，Ctrl+Enter 也做排队，并说明原因。
   - U1 对话正文默认识别本地文件路径（§5.12），保留已有链接、代码块和媒体行为。
7. **R：目录重排**：§3.4、§3.5 的 Fusion、Session、desktop/ui 分组；更正 `factory_guard.py` 里写死的旧模块路径。
8. **D：文档**：重建设计 HTML；更新 `README*`、`CONTRIBUTING.md`、`ROADMAP*`、`docs/project.md`、`docs/development.md`、`docs/knowledge.md`（过期路径全部更正）、`docs/fusion.md`、`docs/newgate-*.md`；在旧评估文档里标明已被本文取代的部分。
9. **未接入的 Observer 与中断续作**
   - **F8 Observer（已定接入）**：只接两类在生产代码里没有替代的检测：同一调用连续 3 次返回相同结果，以及卡住判定。它们同时是 F11 自动续派的刹车。细节见 §5.10。
   - **F10 异常退出的证据对账（已定接入）**：专家会话在回合中途断掉（应用崩溃、进程被杀、连接丢失）时，看原来专家会话里的证据决定怎么推进，绝不重发。
     - 冻结计划（`registry` 里的 `plans.cases`）：恢复团队后，对每个停在 “interrupted; inspect before resuming” 的阶段调用 `checkpoint_evidence.reconcile`。它只读：已开始、没有结果的工具调用，读取现在的文件事实，记成“事后观察”（不算完成证明）；阶段里已有完整的 `submit_report` 且交付物核对通过的，记下回执，推进到下一阶段，不重跑专家。
     - V1.2 工单（SQLite 的 `tasks`、`dispatch`、`results`）：现在没有对账。重启后 `session_driver.observe` 找不到原来的句柄，只能答 `unknown`，`resume.py` 的 `_resume_plan` 因此报 409，整个计划再也派不出新工单。改为：句柄丢失时，读绑定专家的私有会话存档，并核对会话、专家、模型和项目（与 `order_checkpoint.matches` 相同）。存档里回合已结束的，按存档重建正式结果并结算；回合中途断的，按同样的规则记事后观察，正式结果记 `failed`（原因码 `fusion.order.lost_run`），附证据引用，不推断已交付。新文件 `core/fusion/recovery/lost_order.py`。
     - 两条账本共用同一套观察规则和原因码。
   - **F11 预算不够的续派链路（已定）**：设置页的最大步数只限制每个专家的一轮；任务累计上限只认用户在对话里显式指定的值。额度用完后先打断专家，再进入最多 600 秒、不计入预算的收尾，强制调用 `budget_handoff`。未触发累计上限或其他刹车时，Main 按交接重算预算，再派回同一 task id 绑定的专家。逐项修复见 §5.11。

### 5.10 F8 Observer 接入

- **现状。** `core/fusion/observer.py` 只报告事实、不采取行动，共 5 类。超时、超步数、越界写，生产代码已经在执行层拦截（`work_policy` 的步数和时间额度、`session_driver` 的截止时间、`authorize.resolve_write_paths`）。剩下两类没有替代：同一调用连续 3 次返回相同结果，自有循环只给模型加一句提醒（`harness/command_call.py`），原生席位完全不检测；卡住判定（连续 4 轮同样报错且没有改动时，请两个独立模型判断，都以 0.9 以上的置信度判定卡住才报告）。`docs/fusion.md` 把它写成已上线的功能，但开关 `fusion_gates.observer`、`fusion_observer_judgement` 没有任何代码读取，诊断码 U08 也没有地方产生。
- **范围。** `Watch` 只保留重复调用（`repeat`）和卡住判定（`stuck`）。超时、超步数、越界写从 `Watch` 里删掉，交给现有拦截：工具调用次数不等于推理步数，按次数判超预算会误报。
- **接入点。** 自有循环专家每次工具调用结束，由 `harness/command_call.py` 把调用名、参数摘要、结果摘要、写入路径和错误交给这个专家的 `Watch`。原生席位（Devin、Factory、Antigravity）由 `acp/events.py` 的工具调用完成事件交给 `Watch`。开关 `fusion_gates.observer` 关闭时不创建 `Watch`。
- **报告之后。** 在两次工具调用之间暂停专家：自有循环用回合观察器已有的 `finish_requested` 结束本轮，原生席位发 ACP 的 `session/cancel`。保存检查点，正式结果记 `paused`，原因码 `fusion.observer.repeat` 或 `fusion.observer.stuck`，报告写进 Drive；冻结计划记 `Observer:` 开头的原因，产生 U08。这类暂停不自动续派，由 Main 决定继续、改派或接手；Main 选择继续时，派单里要写明换了什么做法。
- **卡住判定。** 仍默认关闭（`fusion_observer_judgement`），打开时才调用两个独立模型；前置条件不满足时不发模型请求。
- **文档。** `docs/fusion.md` 按实际行为改写。
- **测试。** `tests/fusion/test_observer_wiring.py`：自有循环和原生假进程各有一例重复调用被暂停；开关关闭时不暂停；判定关闭时不发模型请求；被报告的工单不自动续派；继续时回到同一专家。

### 5.11 F11 预算续派：规则与逐项修复

**现有骨架（读代码确认，未运行）。** 自有循环专家在 `order_adaptive` 开启、执行结果码为 0、没有未确认写入且回合以 `step_limit` 结束时，才尝试保存检查点（会话 id 和边界指纹，`prepare_order.py`、`order_checkpoint.py`）；捕获到有效检查点才记 `paused`。Main 可用 `task_budget(task_id, 0, last_run_result)` 重算；`resume(1, task_id)` 会重算、授权、入队并派出。派出前核对同一 task id、同一专家、同一会话、同一模型和边界指纹，首包带上次的正式结果。

**规则（用户已确认的要求与相应实施方案，尚未实现）。**

1. 设置页手填的最大步数只限制**每个专家的一轮**，不是整个任务的总步数。每次续派按新一轮重新应用上限，不从手填值扣掉本专家之前轮次或其他专家已用的步数。时间额度也按计划改为按轮计算。单轮额度用完时触发收尾；未触发规则 2 或规则 5 时，Main 据交接重算后自动续派。现有累计扣减见缺口 6。
2. 默认没有任务累计硬上限。上限只来自用户在对话里的显式指定：Main 把它写进 `plan_init` 的 `constraints.user_limits`（Token、步数、时间、续派次数，任选），并附上用户的原话；主机核对这句原话确实出现在本会话的用户消息里，对不上就拒绝这个字段。到了上限，照常收尾，然后停下，告诉用户已经用了多少、还剩什么、要继续得放宽哪一项。
3. 收尾是额度之外的固定兜底，不设提前阈值。任一额度（这一轮的步数或时间，或用户的上限）用完时：
   - **先打断子代理，确认原回合停止**，再在同一专家会话发一次专用收尾请求。不让原回合和收尾并行；被打断且没有结果的调用按 F10 记事后观察。
   - 收尾请求包含专用提示词，并在工具选择层**强制指定 `budget_handoff`**；不允许执行其他工具，普通文本不算有效交接。仅提示模型调用，或仅限制可用工具但不强制选择，都不能算满足约束（缺口 7）。
   - 兜底收尾的上限是 **600 秒**，不是必须等满。到期即停止；无法确认原回合已停、无法强制指定工具，或这次请求没有产出有效交接时，回退到主机截断并保存检查点，不额外发请求。
   - 收尾的用量单独记为“收尾”，不计入这一轮的预算，也不计入用户上限，但照常记账、显示。
4. 去掉内置的硬停：冻结计划每个阶段最多尝试 3 次、最多返工 2 次（`case_budget.py:14-15`），改由规则 5 的刹车判断；时间用完不再记取消（缺口 2）。单次尝试 24 小时的安全上限（`step_budget.MAX_SECONDS`）保留：它只截断一轮，截断后照常收尾、续派。
5. 不属于预算的刹车照常有效，触发时不自动续派，交 Main 决定：用户按停止；Observer 报告重复调用或卡住（F8）；连续两轮交接都没有进展（没有新的已完成项，没有文件变化，未完成项没有减少）。
6. 删除从未生效的调用次数和 Token 上限（用户 2026-12-10 定）。`fusion_max_tokens`（默认 50 万）和 `fusion_max_calls`（默认 8）在 `155553f`（2026-11-17，Fusion 首次合入）加入，但从那时起构建策略一直传 0（`155553f` 的 `app_core.py`，`0a81d6e` 之后的 `fusion_preferences.py:33-34`），设置页也从来没有入口；输入框上方的预算条只在策略本来就有上限时出现，新会话永远不会出现。删除范围是 28 个生产文件、约 130 行：
   - 设置字段及其读写（`profile.py`、`fusion_preferences.py`）；
   - `Policy.max_calls`、`max_tokens` 及其校验；`registry` 和 `task_budget` 的上限检查，以及“用量未知”标志 `unmetered`、`had_unknown`；
   - 各处按上限分支的代码：`title.py`、`debate_bridge.py`、`detail_seat.py`、`factory_seat.py`、`fusion/acp.py`、`work_policy.py`、`task_assemble.py`、`recovery.py`、`agent_team.py`，以及 `session/conversation.py`、`observe.py`、`turn_execution.py`；
   - `team_edits.update_budget`、`fusion.updateBudget` 命令、`session_presentation.py` 的预算字段、`live.ts` 的 `updateFusionBudget`、`Composer.tsx` 的预算条，以及前端类型、归约和模拟数据。
   - 旧存档里的 `maxCalls`、`maxTokens` 读取时忽略，不再写入，由读写对称测试覆盖。Token 用量照常记账。用户在对话里给的 Token 上限由 `user_limits` 实现，“用量未知就阻断”的规则只在那里保留。
7. 用量照常记账和显示：工单卡片显示续派次数、累计用量（收尾单列）和最近一份交接。

**逐项修复（文件路径按目标结构）。**

| 缺口 | 修复 | 主要文件 | 用例 |
|---|---|---|---|
| 1 没有专家写的交接：专家最后一条消息被丢掉（`prepare_order.py:108`），`remaining` 是一句固定文字，重算预算按这句话估 | 额度用完时按规则 3 进入固定兜底收尾，专家调用 `budget_handoff`，字段为 `completed`、`remaining`、`next`、`evidence`（Drive 指针）、`need_steps`、`reason`。主机校验字段齐全、证据指针可读、`completed` 与已确认的写入一致，通过后写进 Drive 和正式结果（`paused`，原因码 `budget.steps`、`budget.seconds` 或 `budget.tokens`）。专家没有调用或格式不对时，回退到主机截断加检查点，标明“未由专家确认”，续派首包要求先核对状态。`work_policy.estimate` 改用专家写的 `remaining` 估算剩余工作量；`need_steps` 只作参考，结果仍受估算曲线约束，专家不能给自己批预算。 | `task/handoff.py`（新）、`tool/declarations.py`、`task/prepare_order.py`、`task/work_policy.py`、`budget/step.py`（兜底常量） | 校验通过与各种不合格；回退路径；收尾用量不计入预算；重算确实用到 `remaining` |
| 2 只有步数用完能续：时间用完记 `cancelled` 并删掉检查点（`session_driver.py:229-237`），Token 不足直接报错 | 时间：这一轮的时间用完时中止当前步骤，进入兜底收尾；兜底内没有交回才截断，但仍保留检查点并记 `paused`（`budget.seconds`），不再记取消；有未确认写入时先按缺口 5 处理。Token：只有用户在对话里给了 Token 上限才有这一项；用完时兜底收尾，然后按规则 2 停下。 | `task/session_driver.py`、`task/task_budget.py`、`task/prepare_order.py` | 步数、时间、Token 各走一遍完整链路 |
| 3 原生席位续不上：没有检查点（`order_checkpoint.py:50`），到步数上限直接失败（`fusion/acp.py:261`） | Devin、Factory、Antigravity 的额度用完时，先发 `session/cancel` 并确认原回合停止，再按规则 3 和缺口 7 收尾；能强制指定的席位经 WittyCode MCP 调用同一个 `budget_handoff`，不能强制的走检查点回退。检查点改为 ACP 会话 id 加上“能用 `session/load` 恢复”的确认；续派用 `session/load` 回到同一会话，首包与自有循环相同。删掉到步数直接失败的分支。 | `task/order_checkpoint.py`、`provider/acp/guarded.py`、`native/guard.py`、`native/tool_bridge.py` | 假 Devin、假 Factory ACP、假 agy 各一例 |
| 4 Main 不会自己续派：指引只写了“明确续作时”才 `resume`（`work_order_tools.py:105`） | 指引改为：收到原因码是 `budget.*` 的暂停后，读结果，调用 `task_budget(task_id, 0, last_run_result)` 重算，再调用 `resume(1, task_id)`；“明确续作时才 resume”只约束其他原因的暂停。`resume` 对预算暂停直接放行，只检查规则 2 的用户上限和规则 5 的刹车，不放行时返回原因码。Main 结束回合前如果还有没续派的预算暂停，主机提醒 Main 一次。 | `tool/work_order.py`、`recovery/resume.py`、`turn/finish.py` | 自动续派到同一 task id、同一专家、同一会话；到用户上限停下；刹车时不续派 |
| 5 有未确认的写入就直接失败（`prepare_order.py:100`） | 先按 F10 的规则对未确认的写入做事后观察，把现在的文件事实写进账本；观察完照常保存检查点并记 `paused`。交接和续派首包列出这些写入“已观察、未确认”，专家续作时先核对。 | `task/prepare_order.py`、`task/order_evidence.py`、`recovery/checkpoint_evidence.py` | 未确认写入的暂停与续作 |
| 6 设置页手填的最大步数在估算时扣掉整个任务已用的步数（`work_policy.py:162-163`），时间也按任务累计扣减（`:184-192`） | V1.2 工单和冻结计划均按规则 1 算每个专家的单轮额度；不扣之前轮次或其他专家的用量。累计用量仍用于记账和核对规则 2 的显式上限。24 小时安全上限只限制一轮（规则 4）。 | `task/work_policy.py`、`budget/case.py` | 专家 A 前几轮合计已达手填步数，续派仍适用同一个单轮上限；同一计划中的专家 B 独立应用上限；手填时间按轮；显式任务上限仍能停下 |
| 7 收尾需要在请求层强制指定工具，不能只靠提示词或权限回调 | 自有循环由协议适配层传递强制工具选择，并验证最终的 `budget_handoff` 调用。原生席位须验证能强制指定该工具并拦住其他工具；仅有 ACP 许可回调或收尾提示不算支持。不满足时按规则 3 回退。 | `task/handoff.py`、`provider/common/`、`provider/acp/guarded.py` | 检查协议实际发出的强制工具选择；只执行 `budget_handoff`；不支持强制的席位不发无约束的收尾请求，保留检查点 |
| 冻结计划 | `budgetReview`（U04）不再等批准：读同一份交接，按规则 2、5 自动续派；`MAX_ATTEMPTS`、`MAX_REPAIRS` 改由规则 5 判断。 | `budget/case.py`、`plan/verification_case.py` | 冻结计划的预算暂停与返工 |

测试集中在 `tests/fusion/test_budget_handoff.py`（含跨轮、跨专家的单轮额度；先打断、后强制工具的一次收尾；用假时钟验证 600 秒到期即回退；无效交接不重试；兜底单独记账；用户上限来源核对；旧上限字段兼容读取）和 `tests/fusion/test_observer_wiring.py`，进程级用例并入 V4。

### 5.12 U1 对话正文中的本地路径自动链接

- **默认开启，只改显示。** 用户发出的消息和助手正文里的 Windows／POSIX 绝对路径、项目相对路径、带 `:行号` 或行号区间的引用，在边界明确时显示为文件链接。相对路径按该会话的项目根解析，点击沿用已有的 `PathRef` 和右侧文件预览；渲染时不查文件、不访问网址，点击后才按现有规则读取或提示。旧对话重新显示即可生效，不改消息原文、存档、复制内容或模型上下文。
- **已有链接优先。** 助手在 Markdown 解析后的普通文本节点识别路径，不先对原始 Markdown 作替换；跳过显式链接、引用式链接、自动网址链接、图片／视频、行内代码和围栏代码，原有反引号路径照旧由 `PathRef` 处理。用户气泡保持原有的纯文本显示语义，仅在非链接文本中识别路径。`https://…`、`localhost:端口` 等地址先识别，不把 URL 里的 `docs/a.md` 误当文件；不改已有链接的显示文字和目标，不渲染嵌套链接。路径外的中文标点、括号不并入目标，文件名中的合法括号等字符保留；边界有歧义时保留原文。流式文本没有确定右边界时暂不链接，消息结尾也作为有效边界。
- **入口与验收。** `Transcript.tsx`、`blocks/Markdown.tsx` 和 `lib/pathref.ts` 复用同一个路径识别规则；只在对话正文启用新识别，不改变 Markdown 文件预览等其他位置。前端用例覆盖绝对／相对路径、行号、中文标点、分片输出，以及同段已有链接、URL、代码、媒体不被抢占或重复链接；V6 用 Electron 点击实际文件和旧链接，核对右栏打开目标与定位行号，重开旧对话时显示相同。

## 6. 测试接入与用例库

- **本地编译测试必须包含新检查：**
  - `scripts/check_ci.py --part python` 增跑 `tests/architecture/`（分层、残留、命名合规、后端注册表）、`tests/provider/`（契约、引导、Grok 官方授权与传输）、`tests/persistence/`、`tests/error/`；
  - `--part frontend` 增跑词表完整性、前端写死文案检查和本地路径链接的渲染回归；
  - `--part windows` 增跑进程级重开、错误日志和对话文件链接的整机用例；
  - `scripts/smoke_release.py` 在安装包目录上跑残留检查。
- **用例库：** 新增 `tests/catalog.json`，把需求编号（本文 §5 的 F、P、E、LZ、I、U、R、D，以及现有功能按模块的编号）对应到具体用例。由 `check_ci.py` 校验：每个需求至少有一个用例，列出的用例都存在。第 0 阶段先把现有约 470 个测试文件按模块录入，列出没有覆盖的功能，并在相应阶段补齐。

## 7. 实施顺序（依赖关系）

| 阶段 | 内容 | 为什么放在这里 | 出口条件 |
|---|---|---|---|
| 0 安全网 | 迁移清单接入检查；残留检查、分层检查、命名检查（先登记现有违例，之后只许减少）；持久化读写对称测试框架；按原会话结构造的合成夹具（不含真实内容）；进程级重开测试；打包冒烟；用例库初版；全部接入 `check_ci.py` | 后面每一步都靠这些检查判断有没有改坏 | 检查能跑；L1 检查记录夹具按预期失败 |
| 1 错误、日志、错误码 | `core/error/`、`codes.json` 与生成文档、返回结构、日志轮转、Electron 日志写入、`error.*` 词表；先只新增，不迁移调用方 | 后续每批修改直接按新契约报错，迁移过程中也能查日志 | 单元测试通过；日志文件名、换块、保留期都已验证 |
| 2 Fusion 持久化正确性 | F1–F7 | 在目录移动前，用测试把正确行为钉住 | L1 检查记录夹具转绿；读写对称测试全绿 |
| 3 Provider 重排 | P1–P3、P9：纯移动和改名，不改行为；后端清单收进注册表；所有引用方在同一批改完 | 收敛和错误迁移要在最终位置上做 | 残留为 0；全量测试通过 |
| 4 ACP 收敛与 Grok 迁移 | P4–P8：Factory 改走 ACP，三个外部循环后端共用 `acp/` 与 `acp/guarded.py`，去掉私有属性访问，取到 Factory 窗口，接入 Antigravity，Factory 支持引导；P10：Grok 订阅切到 Grok Build SDK 官方 OAuth，自有循环不变 | 依赖第 3 阶段的结构和注册表；P10 可与 ACP 改造并行 | L3、L4、L6 清零；Devin、Factory 真实短回合通过（含 Factory 引导）；Antigravity 假进程用例全绿（真实 agy 未安装则记未验证）；Grok 通过假 SDK 契约，真实接入按 V9 验收 |
| 5 目录重排 | R：Fusion、Session、desktop/ui 分组；Fusion 门面；`title`、`summary` 移出；F8–F11 | 依赖第 4 阶段：`native/` 的边界和原生席位的收尾、续派都要在 ACP 收敛后才能定 | L1、L2、L5 达标；异常退出与预算续派的进程级用例通过；全量测试通过 |
| 6 错误迁移完成 | E：旧错误类全部删除，抛出端与捕获端同批切换 | 文件都已在最终位置，每处只改一次 | 仓库里没有旧错误类 |
| 7 本地化 | LZ：界面文案全部进词表，补齐两份词表，加写死文案检查 | 错误文案在第 1 阶段已进词表，这一步完成其余文案 | 两份词表完整；检查为 0 违例；中英界面实看 |
| 8 身份与显示 | I、U（含 U1 对话文件路径自动链接） | 依赖第 6、7 阶段：显示要按新的错误、来源字段和词表来 | 界面实看；旧存档兼容；普通路径能点开，已有链接与媒体行为不变 |
| 9 文档与设计 | D | 代码定型后再写 | 文档里没有过期路径；设计 HTML 重建并核对 |
| 10 总验收 | §9 全部 | 在同一个候选版本上一次核对 | §9 每项都有证据 |

**迁移不留残留：** 不留转发模块、别名模块，也不写 `try: import 旧路径`。每批移动在一次提交里改完全部引用方，包括测试、评测、受版本控制的 sandbox 脚本、文档、打包配置。残留检查同时跑在源码树和安装包目录上。客户端以 exe 启动：新版本装进新目录，要实际验证新装的 exe 能启动、能打开旧会话。

## 8. 这类缺陷（持久化读写不对称）的完整验证

1. 列出所有写入/读取配对：Fusion 账本（专家、分配、指标、误路由）、策略、冻结计划与验证用例、SQLite 工单库（tasks、order_seats、check_seats）、保留团队、会话存档的 save/load、归档清单、Drive、专家目录、参考数据缓存、标题尝试标记、计划状态。
2. 每一对都通过**真实写入接口**生成写入端能产生的所有状态，例如让检查席选中 L1、换主模型让 L1 记录退役、暂停团队后写回任务。断言能读回，且读写往返结果一致。
3. 断言读取端接受的取值集合与写入端完全相同（共用同一个定义），以后再加角色或席位，不会只改一边。
4. 故意破坏字段：要报出精确的原因码，原字节不变。
5. 进程级验证：用假后端跑出 L1 检查工单，完全退出，新进程打开并续发，第二条只发一次，不重新派工。
6. 原个案：用最终构建在内存里只读恢复原存档，必须通过，且哈希和修改时间不变；再用安装版 exe 在隔离资料目录里打开存档副本。

## 9. 总验收

| 编号 | 内容 | 判定 |
|---|---|---|
| V1 | ruff；分层 L1–L7；残留；命名合规；前端类型检查；写死文案检查 | 0 违例 |
| V2 | 契约测试（含引导）跑遍 chatgpt、api、grok、devin、factory、antigravity；Grok 另按 §3.8 跑假 SDK 授权与传输用例 | 契约全部通过；Grok 无外部 Agent 接管工具、无 API Key 计费回退 |
| V3 | §8 的持久化对称全集 | 全部通过 |
| V4 | 进程级重开续发；异常退出后按证据对账（冻结计划和 V1.2 工单各一例）；单轮步数／时间用尽后的收尾与续派；显式累计上限（含 Token 上限）用尽后的收尾与停止 | 重开续发只发一次、不重派；异常退出不重发，计划不卡在 409；先打断，再发一次强制 `budget_handoff` 的收尾请求，最多 600 秒，失败留检查点；未触发刹车时续派回到同一 task id 的同一专家和会话，按新一轮应用单轮额度；用户累计上限、用户停止、Observer 报告或连续两轮没有进展时不自动续派 |
| V5 | 原个案只读恢复和安装版打开副本 | 恢复通过，原存档不变 |
| V6 | 隔离窗口实看并截图：中英两种界面语言；Factory 窗口数字；Plan 徽标只在 Plan 来源出现；错误显示码和文案；恢复失败后 Fusion 标记仍在；引导按钮按后端能力显示，引导失败的提示没有「。。」；Antigravity 设置页；工单卡片的续派次数、累计用量和最近一份交接；U1 普通路径、原有链接和 URL 在同段显示 | 截图核对；实点 U1 的新旧链接，文件目标与行号正确，原有链接与媒体无回归 |
| V7 | 打包、安装、启动 exe；人为制造错误，检查 `logs\error.YYYYMMDD.N.log` 的换块和保留；在安装包上跑残留检查 | 日志可按原因码查到且已脱敏；没有残留 |
| V8 | 已安装的 0.4.0 与新版互读存档 | 双向可读，不改字节。0.4.0 本来就读不出 L1 记录，如实记录 |
| V9 | 已约定的五组真实模型矩阵（Grok 按 §3.8 验 OAuth 订阅接入后的普通会话与 Fusion 工单）；Factory 和 Devin 经 ACP 的短回合（含窗口、受控席和回合中途引导一次）；Antigravity 真实短回合（本机装有 agy 才跑，否则记未验证） | 逐格有回执；沿用 1 亿 Token 累计总账，有未结请求就停；Grok 计入订阅额度且跑在 WittyHarness 和 Fusion 自有循环，不用 API Key 或 SDK Agent 替代 |
| V10 | `scripts/check_ci.py --clean` 全部分组；`tests/catalog.json` 没有缺用例的需求 | 全绿 |

没跑的写“未验证”，不能用其他组的结果抵扣。

## 10. 覆盖核对表（本轮之前提出的所有问题）

| 问题 | 计划项 |
|---|---|
| 原会话恢复失败（L1 检查记录被拒） | F1、F2、V3–V5 |
| `_retain_task` 丢 `enabled=False` | F3 |
| 恢复失败无日志、无原因码，桌面只回文字 | F7、§4 |
| DEAD 状态丢 Fusion 标记；`_include_linked` 置 `fusion=False` | F4、F5 |
| 取证席三处缺陷（漏捕异常、代码围栏、点开头路径） | F6 |
| Plan 徽标、提问卡、交接分割线、PDF 提示、导入向导等显示错误 | U、LZ |
| 对话正文的纯文本文件路径不能点击；自动识别不能与已有链接冲突 | U1、§5.12、V6 |
| 日志器名 `desktop.chatgpt`、回执里出现 `ChatGPTError` 类名 | U、E |
| API 流内错误码撞上登录文案 | §4.3、E |
| `ChatGPTError` 被当成万能错误；本地存储、原生席错误混用 | §4.1、E |
| 引擎身份 `chatgpt` 与供应商混用及漏掉的消费者 | I |
| Factory 拿不到上下文窗口 | P5 |
| Factory 协议版本落后、接入方式 | P4、P6 |
| provider 下 Factory、Grok 平铺，`openai/` 混放 API Key 路线 | P1、P3 |
| 各后端同职责命名不一 | §3.3、V2 |
| Antigravity 接入（本轮新增需求）与合规约束 | P7、§1 第 10 条、§3.6、V2、V9 |
| Factory 不支持引导；提示出现「。。」；不支持引导时仍显示引导 | P8、U、LZ、V2、V6、V9 |
| 后端清单分散多处、彼此不一致 | P9、§3.7、V1 |
| Grok 订阅迁移到 Grok Build SDK 官方授权，保留 WittyHarness 和 Fusion 循环 | P10、§3.8、V2、V9 |
| Fusion 绕过 provider、私有属性访问、两套会话实现 | P4、L1、L6 |
| Fusion、Session、desktop/ui 平铺 | R |
| `title`、`summary`、`backends` 放错位置 | §3.4、R |
| 循环 import | F9、L5 |
| 两个未接入的模块 | F8、F10、§5.9 |
| 异常退出后 V1.2 工单的计划卡在 409 | F10、V4 |
| 预算用完：没有专家交接、重算按固定句子估、时间和 Token 用完不能续、原生席位不能续、Main 不会自己续派 | F11、§5.11、V4 |
| Observer 的开关和 U08 没有生产者，文档写成已上线 | F8、§5.10 |
| 内置硬停（每阶段最多尝试 3 次、返工 2 次），时间用完记取消 | F11 规则 4、§5.11 |
| 从未生效的调用次数与 Token 上限（设置默认 50 万、预算条） | F11 规则 6（删除） |
| 收尾要先打断专家，强制交接工具，最多 600 秒，且不挤占预算 | F11 规则 3、缺口 7、V4 |
| 手填最大步数被当作整个任务的累计上限 | F11 规则 1、缺口 6、V4 |
| 设计 HTML 缺陷、说明文档过期 | §2、D |
| 没有本地错误日志、没有错误码定义文件 | §4、E |
| 界面没有走本地化 | LZ |
| 本地测试缺少这些检查、没有用例库 | §6、V10 |
| 迁移残留（含 `factory_guard.py` 里写死的旧模块路径） | §7、R、V7 |
| 安装版 exe、旧版兼容、真实模型矩阵 | V7–V9 |
| 上一份评估“不放宽拒绝条件”的错误约束 | §8 第 4 条（以本文为准） |

## 11. 工作量（估算，不是承诺）

第 0 阶段 2–3 工程日，第 1 阶段 2–3，第 2 阶段 1–2，第 3 阶段 3–4，第 4 阶段 5–7，第 5 阶段 12–16，第 6 阶段 3–5，第 7 阶段 5–8，第 8 阶段 2–4，第 9 阶段 1–2，第 10 阶段 2–4（不含真实模型的等待时间），补充 P10、U1 前合计约 38–58 工程日。新增项尚未估算。
