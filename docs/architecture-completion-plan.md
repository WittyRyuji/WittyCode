# 架构迁移收尾：Provider、Fusion、错误体系的完整修复计划与验证方案

基线：`dev · 397216d`（代码与 `5a5c5dc` 相同），2026-12-10。本文是实施计划，不是实施记录。它整合并取代下面三份评估里互相冲突的部分：`docs/wittyharness-fusion-impact-assessment.md`（身份与错误契约）、`docs/provider-fusion-layout-assessment.md`（分层与逐文件分析），以及一份不进库的独立审查。三份评估的事实部分仍然有效；凡有冲突，以本文为准。

**交付方式：** 一次完整交付。内部按 §6 的依赖顺序分批提交，每批都保持全量测试为绿；最终在同一个候选版本（安装版 exe）上完成 §8 的全部验证才算结项。不接受“先修一个点”的缩减交付。

## 1. 本轮新确认的事实

1. **原会话的根因已确认，核对时只读。** 那份存档的 Fusion 账本里有 31 条专家记录，其中 6 条是 L1 检查工单，`role="main"`、`seat="L1"`、`stage="work_order"`（4 条 done、2 条 failed），模型就是 Main 的 Plan 模型。用当前代码在内存里执行 `FusionRegistry.from_json`，抛出 “The expert record is invalid.”；只在内存里去掉这 6 条，`from_json` 和 `restore_registry` 都能通过，`enabled` 为 True，主模型和会话模型一致。所以“主模型不一致”和 `_retain_task` 丢 `enabled=False` 都不是这次的原因，但后者仍是要修的缺陷。核对前后存档的 SHA-256 和修改时间都没变。
2. **Factory 的接入方式。** WittyCode 用 `droid exec --input-format stream-jsonrpc --output-format stream-jsonrpc` 和 Droid CLI 自己的 JSON-RPC 协议通信（`droid.*` 方法），协议版本钉在 `1.221.0`，而官方参考已经是 `1.406.0`。它不是 ACP，也不用 SDK（Droid SDK 只是同一协议的封装，只在开发虚拟环境里存在）。另外，Droid CLI 官方也支持 ACP：`droid exec --output-format acp`，JetBrains 和 Zed 就是这么接的。两个版本的协议里，`droid.list_models` 都没有上下文窗口字段，窗口只能用按会话调用的 `droid.get_context_stats` 取（结果里的 `limit`）。
3. **本地没有任何错误日志。** Python 只用 `logging.basicConfig(stream=sys.stderr)` 记录 WARNING 以上的级别，Electron 用 `child.stderr.resume()` 把它丢弃；整个仓库没有写文件的日志处理器。
4. **打包方式。** `scripts/build_release.py` 把 `core`、`desktop`、`workspace`、`config` 整棵树复制进安装包并预编译；新版本装进新的 `app-<版本>` 目录。模块移动会被自动打包，但目前没有任何检查能拦住源码树里残留的旧文件。持久化数据里不存 Python 模块路径（没有 pickle，也没有把 `__module__` 写盘），移动文件不影响旧存档。
5. **说明文档已过期。** 按文档里提到、但仓库里已不存在的路径计数：`docs/project.md` 10 处，`docs/knowledge.md` 30 处，`docs/newgate-architecture-check.md` 11 处，`docs/handoff.md` 89 处（这份是历史记录）。
6. **异常类没有统一基类。** `core`、`desktop` 里有 60 多个异常类，各自继承 `Exception` / `ValueError` / `RuntimeError`。`ChatGPTError` 出现在 34 个文件，`FusionError` 21 个，`RequestNotSent` 8 个；`ChatGPTModel` 被拿来描述所有模型（5 个文件）。

## 2. 设计 HTML 的缺陷

设计稿在 `outputs/architecture/fusion-task-v1-design/`（源文件 `source/design.py`，由 `build.py` 生成）。现在代码里的平铺和乱放直接来自它：

1. **没有分组。** 它列出 55 个 `core/fusion/` 路径，除 `drive/` 外全部平铺，代码因此长成一级目录 85 个文件。
2. **把后端传输放进了 Fusion。** `acp.py`、`acp_server.py`、`factory_seat.py` 都被规定在 `core/fusion/`。结果是 Devin 有两套 ACP 会话（Fusion 那套还通过私有属性 `engine._client_factory` 建连），Factory 也有两套会话实现（`provider/factory_session.py` 和 `fusion/factory_guard.py`）。
3. **把通用能力放进了 Fusion。** `title.py`（所有会话的首条标题）、`summary.py`（受控原生模型的摘要）、`backends.py`（全局的模型来源表）都放在 Fusion。
4. **没有 provider 标准。** 设计只写了 `acp/` 的 7 个文件、`api/`、`openai/{responses,subscription}`，Factory 和 Grok 的位置没有定义，于是散在顶层；各后端同一种职责的文件名和接口名各不相同（§3.3）。
5. **没有错误契约和日志要求。** 没有分领域的错误、错误码、返回结构，也没有本地日志。
6. **没有持久化结构的对称约束。** 写入端和读取端各写一份校验规则，L1 检查记录正是这样“写得进、读不出”的。
7. **内容已过期。** 它列出的 `allocation.py`、`dispatch.py`、`main_journal.py`、`review_policy.py`、`runtime.py` 在代码里都不存在，而后来新增的大量文件它没有覆盖。

修正方式：先更新设计源文件并重建 HTML（§6 第 8 阶段），把本文的目标结构、接口规范、错误契约和对称约束写进设计；代码对齐新设计。

## 3. 目标架构

### 3.1 分层规则（全部写成自动检查）

- **L1**：`core/fusion` 只能通过 `core.provider.contracts` 和中立模块（`inference`、`model`、`errors`）使用 provider，不能 import 任何后端包。
- **L2**：`core/session` 和 `desktop` 只能通过 `core.fusion` 的门面（包的 `__init__` 导出）使用 Fusion。
- **L3**：后端包之间互不 import；后端包可以用协议包（`wire/`、`acp/`、`rpc/`）和中立模块。
- **L4**：协议包不 import 任何后端包。
- **L5**：包内没有循环 import。
- **L6**：不跨包访问私有属性（比如 `engine._client_factory`）。

### 3.2 core/provider 目标目录

```text
core/provider/
  contracts.py   各职责的 Protocol 接口（§3.3）
  model.py       中立的 ModelInfo，取代用 ChatGPTModel 描述所有模型
  inference.py   中立事件和请求信封（已有）
  errors.py      推理错误的发送阶段等中立事实（§4）
  sources.py     模型来源前缀注册表（原 fusion/backends.py）
  discovery.py   并发读取模型来源（原 model_discovery.py）
  http.py        共享 HTTP 客户端（原 openai/http.py；chatgpt、api、grok 都在用）
  wire/          HTTP 模型 API 的线路协议，与后端无关
    sse.py  responses.py  anthropic_messages.py  chat_completions.py  bedrock_converse.py  aws_sigv4.py
  rpc/           原生进程 stdio JSON-RPC 的底座
    jsonrpc.py  ordered.py  errors.py
  acp/           Agent Client Protocol 客户端，与具体后端无关
    client.py  session.py  turn.py  events.py  items.py  interaction.py  history.py  options.py  values.py
  chatgpt/       GPT Plan（自有循环）
    account.py  auth.py  models.py  transport.py  errors.py  input.py
  api/           API Key 供应商（自有循环），包含 OpenAI Key 的 Responses 路线（原 openai/api_route.py）
    account.py  models.py  transport.py  errors.py  （以及 draft、discovery 等编辑器专用模块）
  grok/          Grok 订阅（自有循环），由 grok.py 拆出
    account.py  auth.py  models.py  transport.py  errors.py
  devin/         Devin（外部循环，经 acp/）；现在 acp/ 里属于 Devin 的部分全部移到这里
    locate.py  account.py  models.py  engine.py  session.py  side.py  policy.py  guarded.py  errors.py
  factory/       Factory（外部循环，经 droid stream-jsonrpc）
    locate.py  account.py  models.py  client.py  engine.py  session.py  history.py  index.py  guarded.py  errors.py
```

几个归属说明：`protection.py`（DPAPI）连插件连接器的认证也在用，移到 `core/protection.py`，和 `file_lock.py`、`sensitive_text.py` 这些共享工具放在一起；`acp/side_policy.py` 是所有引擎共用的侧问题工具，移到 `core/session/side_policy.py`。

现在的 `acp/` 其实就是 Devin 后端：`account`、`locate`、`models`、`engine`、`errors`、`policy` 写的都是 Devin。按“`acp/` 面向协议”的原则，协议部分留在 `acp/`，Devin 特有部分移到 `devin/`。以后如果 Factory 改走 ACP，可以直接复用 `acp/`。

### 3.3 同职责同名的接口规范

每个后端包，同一种职责用同一个文件名、同一个类名格式、同一组方法。`contracts.py` 定义 Protocol，所有后端跑同一套契约测试。

| 职责 | 文件 | 类名 | 必须提供 | 适用后端 |
|---|---|---|---|---|
| 账号状态 | `account.py` | `<Backend>Account` | `snapshot()`、`sign_out()`、`add_listener()` | 全部 |
| 交互登录 | `auth.py` | `<Backend>SignIn` | `start()`、`cancel()`、`result()` | chatgpt、grok |
| 模型目录 | `models.py` | `<Backend>Models` | `list_models() -> list[ModelInfo]`、`model_info(id)`、`model_window(id)`、`invalidate()` | 全部 |
| 推理传输 | `transport.py` | `<Backend>Transport` | `stream(request) -> AsyncIterator[Event]` | chatgpt、api、grok |
| 线路协议 | `wire/<协议>.py` | 模块函数 | `build_body(request, route)`、`read_stream(source, origin)`、`failure(payload)` | 协议包 |
| CLI 发现 | `locate.py` | 模块函数 | `locate(configured) -> Path \| None` | devin、factory |
| 原生引擎 | `engine.py` | `<Backend>Engine` | `list_models`、`model_info`、`model_window`、`list_sessions`、`open_new`、`open_saved`、`close_all`、`path_changed` | devin、factory |
| 原生会话 | `session.py` | `<Backend>Session` | `open`、`send_prompt`、`steer`、`interrupt`、`update_settings`、`close`、`context`、`summarize_binding` | devin、factory |
| 历史投影 | `history.py` | 模块函数 | `replay(transcript, raw)` | devin、factory |
| 受控执行（给 Fusion） | `guarded.py` | `<Backend>GuardedRunner` | `start(policy)`、`prompt(text, before_send, on_accept)`、`close()`，并报告派发阶段 | devin、factory |
| 侧问题 | `side.py` | `<Backend>Side` | `ask(prompt, ...)` | 需要的后端 |
| 权限映射 | `policy.py` | 模块函数 | `levels()`、`to_native(level)` | devin、factory |
| 错误 | `errors.py` | 见 §4 | `classify(...) -> WittyError` | 全部 |

现在同一种职责的名字各不相同，这次要全部统一：请求组包有 `anthropic_body`、`chat_body`、`converse_body`、`responses_body`、`build_request`、`prepare_responses`；流解码有 `read_anthropic`、`read_chat`、`read_converse`、`read_events`；失败映射有 `api_failure`、`bedrock_failure`、`failure_of`、`inference_failure`、`error_from_body`；账号有 `PlanSubscription`、`GrokSubscription`、`AccountStore`；模型目录有 `PlanDirectory`、`FactoryDirectory`（它还混着 CLI 发现）。

### 3.4 core/fusion 目标目录

按 `docs/provider-fusion-layout-assessment.md` §4 的逐文件归类分子包：`team/`、`catalog/`、`context/`、`routing/`、`reference/`、`plan/`、`task/`、`check/`、`turn/`、`tool/`、`budget/`、`recovery/`、`discussion/`、`native/`、`drive/`。在那份归类的基础上再改几处：

- `native/` 只留 Fusion 自己的部分：`tool_bridge.py`（原 `acp_server.py`，给原生进程用的私有 MCP 工具桥）、`guard.py`（工具白名单、报告和路由提交）、`seat.py`（把席位绑到 provider 的 `GuardedRunner`）。会话传输全部进 `provider/devin/guarded.py` 和 `provider/factory/guarded.py`。
- `title.py` 的请求执行移到 `core/harness/title.py`（提示词和清洗仍在 `core/session/title.py`）；Fusion 只留预算和计量钩子，`title_job.py` 归 `team/`。
- `summary.py` 并入 `core/harness/native_summary.py`，传输部分走 provider 的 `GuardedRunner`。
- `backends.py` 移成 `core/provider/sources.py`。
- 拆掉 10 组互相 import：`protocol` 和 `task_*` 共用的回执和类型拆到 `task/types.py`；`agent_team`、`assembly`、`main_orders` 之间改为单向依赖；`recovery_ledger` 和 `verification_case` 也改成单向。
- `observer.py`、`checkpoint_evidence.py` 现在只有测试在引用：对照设计判断，要么接进生产路径并补测试，要么删除。结项时不能有只供测试的生产模块。
- `core/fusion/__init__.py` 作为门面，只导出 session 和 desktop 需要的入口。

## 4. 错误体系和本地日志

### 4.1 命名与层级

| 类 | 用于 | 现在对应的 |
|---|---|---|
| `WittyError` | 所有错误的公共基类，带 `code`、`msg`、`detail`、`reason`、`domain` | 无 |
| `WittyHarnessError` | 自有循环：Plan / API / Grok 的推理、流、HTTP，自有会话的检查点、锁、归档，循环控制，以及这三个后端的账号和登录 | `ChatGPTError`、`RequestNotSent`、`AuthError`、`PlanNotEnabled`、`GrokError`、`InferenceError`、`PlanRevisionRejected`，以及检查点等写盘错误 |
| `ACPError` | 经 ACP 的外部循环（Devin） | `DevinError`、`DevinNotFoundError`、`DevinSignedOutError`，Fusion ACP 席位用的 `ChatGPTError(code="fusion_acp*")` |
| `FactoryError` | 经 droid stream-jsonrpc 的外部循环 | `FactoryTurnDisconnected`、`FactoryGuardUnavailable`，Factory 席位用的 `ChatGPTError(code="fusion_factory*")` |
| `WittyFusionError` / `WittyFusionRestoreError` | Fusion 团队、派工、恢复 | `FusionError`、`DomainError`、`StartRefused`、`DebateError`，恢复时包装用的 `ChatGPTError(code="fusion")` |
| 其他领域错误 | 工具、扩展、记忆、导入、存储、界面 | `ToolError`、`McpError`、`PluginError`、`MemoryRejected`、`ArchiveError`、`AppError` 等，保留类名，但都继承 `WittyError` 并带错误码 |

“请求是否已发出”不再靠子类（现在是 `RequestNotSent`）表达，改成错误上的 `sent` 字段，取值为 `no` / `yes` / `unknown`。重试、退费、撤回派工都按这个字段判断，且保持现有语义：没有证据证明未发出，就不按“未发出”处理；用量未知就阻断，不能当成零。

### 4.2 错误码（参考 HTTP）

| 码 | 含义 | 例 |
|---:|---|---|
| 400 | 请求或参数无效 | 附件不可读、模式名错误 |
| 401 | 需要登录或凭据失效 | ChatGPT 登录过期、Grok 令牌失效 |
| 403 | 被策略或权限拒绝 | 套餐未授权、受控席守卫拒绝 |
| 404 | 对象不存在 | 会话存档找不到、模型不在目录里 |
| 408 | 本地等待超时 | 登录等待超时 |
| 409 | 状态冲突 | 会话忙、存档与冻结绑定不符、恢复时主模型不符 |
| 413 | 内容过大 | 回复超过上限 |
| 422 | 存档内容无效 | 损坏的专家记录 |
| 423 | 被占用 | 会话被另一个窗口占用 |
| 429 | 限流或额度用完 | 供应商返回 429 |
| 499 | 用户取消 | 停止本轮 |
| 500 | 循环控制内部错误 | `{500, "loop control internal error", "..."}` |
| 502 | 上游返回异常 | 流中断、上游报错 |
| 503 | 后端不可用 | 找不到 CLI、后端已停用 |
| 504 | 上游超时 | 流空闲超时 |
| 507 | 本地存储失败 | 检查点或归档写入失败 |

每个错误还带一个稳定的 `reason`（例如 `fusion.restore.expert_record`、`harness.checkpoint.write_failed`、`acp.prompt.no_report`），用于检索和测试。

### 4.3 返回结构与展示

- **服务端：** 回复失败时不再只回一段文字，改成 `{"ErrorCode": 500, "ErrorMsg": "loop control internal error", "ErrorDetail": "..."}`。会话里显示的错误条目也带这三项。
- **转换：** `desktop/ui/errors.py` 只保留一个转换器：`WittyError` 直接序列化；没被识别的异常记为 500，并写日志。
- **页面：** 显示 `ErrorMsg` 和 `ErrorCode`，`ErrorDetail` 可以展开。前端新增一个 `WittyErrorPayload` 类型。
- **脱敏：** `ErrorDetail` 不含令牌、密钥、凭据，不含供应商原文（只留白名单字段），不含文件正文和用户消息。登录文案只用于真正的登录流程，推理错误码不再去匹配登录文案。

### 4.4 本地日志

- **位置：** `%APPDATA%\WittyCode\logs\errors_YYYYMMDD.log`。用 `--settings` 打开的隔离窗口，写到各自资料目录下的 `logs\`。安装目录按版本区分且可能不可写，所以不放在那里。
- **默认只写这一个文件：** 记录所有返回给用户的错误和所有未预期的异常。每行一条 JSON：时间、`ErrorCode`、`ErrorMsg`、`ErrorDetail`、`domain`、`reason`、后端、逻辑会话 id、阶段、`sent`、异常类型和脱敏后的调用栈。
- **两个进程都写：** Python 服务和 Electron 主进程都写同一个文件。Electron 负责 Python 崩溃、断连这类 Python 自己记不到的错误。按行追加，并加文件锁。
- **轮转与保留：** 按日期换文件，保留天数待定（见 §9），单文件设大小上限。调试日志另设开关，默认不写。
- **验收：** 打包版里人为制造一次恢复失败和一次推理失败，能在 `logs\errors_YYYYMMDD.log` 里按 `reason` 查到，并且日志里没有凭据和正文。

## 5. 修复清单（全部必做）

**F：Fusion 正确性**
- F1 专家记录读写对称：读写共用同一张席位/角色表（`SEAT_ROLE` 及 `allows_order` 的定义域），读取端放行 `stage="work_order"`、`seat="L1"`、`role="main"` 的记录，包括 retired 的。
- F2 `desktop/frontend/types.ts` 的 `fusionRole` 补上 `"main"`；所有展示角色的地方都能显示 L1 检查席。
- F3 `_retain_task` 在团队暂停时保留 `enabled=False`。
- F4 `shows_fusion` 在 DEAD 状态下保留 WittyFusion 标记；F5 `sidebar_listings._include_linked` 不再硬把头行设成 `fusion=False`。
- F6 取证席：捕获推理错误；允许回复带代码围栏，并能在步数内纠错；用白名单放行 `.github/`、`.githooks/`、`.gitignore`、`.witty_map.md` 等非敏感路径。
- F7 恢复失败抛 `WittyFusionRestoreError`，带精确的 `reason` 和检查阶段；写日志，界面显示错误码；拒绝时不改存档。
- F8 两个只有测试引用的模块（§3.4）；F9 拆掉 10 组互相 import。

**P：Provider**
- P1 按 §3.2 移动和拆分，按 §3.3 统一命名；P2 中立 `ModelInfo` 取代 `ChatGPTModel`；P3 `api_route.py` 移进 `api/`，`http.py`、`sources.py`、`protection.py` 移到 §3.2 指定的位置。
- P4 原生受控执行收敛：Devin 和 Factory 各只保留一套会话实现，Fusion 通过 `GuardedRunner` 调用，去掉私有属性访问。
- P5 Factory 上下文窗口：在唯一的会话实现里调用 `droid.get_context_stats`；假对端改成和真实协议一致。
- P6 Factory 协议版本：核对 `1.221.0` 和当前 `1.406.0` 的差异，决定升级还是保持，并写进测试的协议断言。

**E：错误与日志**：§4 全部内容。抛出端和捕获端按领域同批切换：`turn_execution.fail`、`router._commit`、`session/turn_flow`、`detail_dispatch`、`debate_bridge`、`title`、`desktop/ui/errors.py`、`evals/runner.py`、受版本控制的 `sandbox/mutate_*.py`。

**I：引擎身份**：按 `wittyharness-fusion-impact-assessment.md` 的 C 部分执行，运行时规范化为 `wittyharness`，读旧值兼容；保留 `cg:` 行键、`chatgpt:` 模型前缀和存档目录。补上漏掉的消费者：`desktop/frontend/page/reducer.ts` 的 `ALL_ENGINES`、`ImportWizard.tsx`、`core/session/side_request.py`、`core/session/indexed_store.py`、`desktop/ui/session_tabs.py`、`desktop/sidebar.py`。

**U：显示**：`provider-fusion-layout-assessment.md` §5.2 的 11 处全部改正。只有确认来源是 GPT Plan 才显示 Plan；会话引擎显示 WittyHarness，团队模式显示 WittyFusion；来源未知就显示未知；日志器不再叫 `desktop.chatgpt`。

**D：文档**：更新设计源文件并重建 HTML，重建代码逻辑图；更新 `README*`、`CONTRIBUTING.md`、`ROADMAP*`、`docs/project.md`（模块图）、`docs/development.md`、`docs/knowledge.md`（过期路径全部更正）、`docs/fusion.md`、`docs/newgate-*.md`；在三份评估文档里标明已被本文取代的部分。`docs/handoff.md` 的历史段落保持原样，只在“当前状态”追加新的一条。

## 6. 实施顺序（依赖关系）

| 阶段 | 内容 | 为什么放在这里 | 本阶段出口 |
|---|---|---|---|
| 0 安全网 | 迁移清单（旧路径到新路径，机器可读）；残留检查；分层规则检查（先登记现有违例，之后只许减少）；持久化读写对称测试框架；按原会话结构造的合成夹具（含 6 条 L1 记录，不含真实内容）；进程级重开测试；打包版冒烟脚本；记录基线全量结果 | 后面每一步都要靠这些检查判断有没有改坏 | 新检查能跑；L1 夹具按预期失败（先红） |
| 1 错误与日志基础 | `WittyError` 及各族基类、错误码表、返回结构、日志写入、服务端回复、前端展示（只新增，暂不迁移调用方） | 后续每批修改直接用新契约报错，迁移过程中也能查日志 | 结构、脱敏、日志的单元测试通过 |
| 2 Fusion 持久化正确性 | F1–F7 | 在目录移动前用测试把正确行为钉住；原个案的恢复问题在这一步解除 | L1 夹具转绿；对称测试全绿 |
| 3 Provider 重排 | P1–P3：纯移动和改名，不改行为；所有引用方（core、desktop、tests、evals、受控 sandbox 脚本、文档）在同一批改完 | 后面的收敛和错误迁移要在最终位置上做，避免同一处改两次 | 残留为 0；分层规则 L3、L4 达标；全量通过 |
| 4 原生执行收敛 | P4–P6 | 依赖第 3 阶段的 `acp/`、`devin/`、`factory/` 结构 | 每个原生后端只有一套会话实现；L6 达标；Factory 显示窗口 |
| 5 Fusion 重排 | §3.4 的子包、门面，`title`、`summary` 移出，F8、F9 | 依赖第 4 阶段：`native/` 的边界要在收敛后才能定 | L1、L2、L5 达标；全量通过 |
| 6 错误迁移完成 | E：按领域把旧异常全部换成新族，抛出端和捕获端同批切换；删除 `ChatGPTError` 等旧类 | 文件都已在最终位置，每处只改一次 | 仓库里没有旧错误类；登录文案只出现在登录流程 |
| 7 身份与显示 | I、U | 依赖第 6 阶段，界面要按新错误和来源字段显示 | 界面实看通过；旧版存档兼容 |
| 8 文档与设计 | D | 代码定型后再写，避免文档反复改 | 文档里没有过期路径；设计 HTML 重建并核对 |
| 9 总验收 | §8 全部 | 在同一个候选版本上一次核对 | §8 清单全部有证据 |

## 7. 迁移不留残留

- 每批移动在一次提交里完成，包括全部引用方、测试、评测、受版本控制的 sandbox 脚本、文档引用和打包配置。
- 不留转发模块，不留别名模块，不写 `try: import 旧路径`。
- **残留检查（自动）：**
  1. 旧路径上没有文件；
  2. 仓库里搜不到旧的模块路径和旧类名。历史记录类文档列入明确的白名单，其余一律不许出现。
  3. 从干净检出打包；在安装包目录上再跑一遍残留检查，确认没有旧模块，也没有旧的 `.pyc`。
- 安装版：新版本装进新的 `app-<版本>` 目录，旧目录里的模块不会被加载；要实际验证新安装的 exe 能正常启动、能打开已有会话。

## 8. 验证方案

| 编号 | 内容 | 判定 |
|---|---|---|
| V1 静态 | ruff；分层规则 L1–L6；残留检查；命名合规检查（每个后端包有 §3.3 规定的文件和类）；前端类型检查 | 全部为 0 违例 |
| V2 契约 | 同一套契约测试参数化跑遍 chatgpt、api、grok（自有循环）和 devin、factory（外部循环），覆盖账号、模型目录、传输、错误分类和受控执行 | 每个后端都通过同一套用例 |
| V3 持久化对称（这类缺陷） | 列出所有“写入/读取”配对：注册表的专家、分配、指标、误路由；策略；冻结计划和验证用例；SQLite 工单库（tasks、order_seats、check_seats）；保留团队；会话存档 save/load；归档清单；Drive；专家目录；参考数据缓存；标题尝试标记；计划状态。对每一对，**通过真实写入 API** 生成写入端能产生的所有状态（例如让检查席选中 L1、换主模型让 L1 记录退役、暂停团队后写回任务），再断言能读回、读写往返结果一致；另外断言读取端接受的取值集合与写入端完全相同（共用同一个定义）；再故意破坏字段，断言抛出精确的 `reason` 且原字节不变 | 全部通过，并能证明读写共用同一个定义 |
| V4 进程级重开 | 用假后端跑一个产生 L1 检查工单的 Fusion 会话，完全退出，再用新进程打开同一会话并发送第二条 | 能续发；第二条只发送一次；没有重新派工 |
| V5 原个案 | 用最终构建在内存里只读加载原会话存档并执行恢复；把存档复制到隔离资料目录，用安装版 exe 打开 | 恢复通过；原存档哈希和修改时间不变；隔离副本里输入框可用 |
| V6 界面 | 隔离窗口实看并截图：Factory 窗口数字；Plan 徽标只在 Plan 来源出现；错误显示错误码；恢复失败后 Fusion 标记还在；提问卡、导入向导、交接分割线的来源文字 | 截图核对 |
| V7 安装版 | 打包、安装到隔离目录、启动 exe；人为制造错误，检查 `logs\errors_YYYYMMDD.log`；在安装包上跑残留检查 | 日志可按 `reason` 查到且已脱敏；没有残留 |
| V8 兼容 | 已安装的 0.4.0 读新版写的存档；新版读 0.4.0 写的存档（用合成资料目录） | 双向可读；不改字节；不新增会话。0.4.0 本来就读不出 L1 检查记录，这一点如实记录，不算新问题 |
| V9 真实模型 | 已约定的五组矩阵（每层五个模型各跑一次；首轮取证、工单标记、完全关闭重开、第二条只发一次、核对用量）；外加 Factory 一次短回合（窗口与 `get_context_stats` 一致），以及 Devin 受控席经 provider 调用 | 逐格有回执；沿用 1 亿 Token 累计总账，只用余额，有未结请求就停 |
| V10 全量回归 | Python 全量测试、前端单测、桌面构建 | 全绿 |

结项清单：§5 每一项都有对应的测试或截图，§8 每一项都有记录。没跑的写“未验证”，不能用其他组的结果抵扣。

## 9. 待定事项

1. Factory 继续走 droid stream-jsonrpc，还是改走 ACP（`droid exec --output-format acp`）：受控席依赖的 `restrictToolIds`、`toolExecutionMode` 等设置目前只在 stream-jsonrpc 里有，ACP 是否支持需要先探测。建议先保持现状，在第 4 阶段探测后再定。
2. Factory 协议版本从 `1.221.0` 升到当前版本：在第 4 阶段核对差异后定。
3. ChatGPT 和 Grok 的登录错误按 §4.1 归入 `WittyHarnessError`（`reason` 前缀为 `auth.`），还是保留后端名的子类。
4. 错误日志保留多少天、单文件上限多大。
5. `observer.py`、`checkpoint_evidence.py` 接入还是删除（第 5 阶段对照设计给出结论）。

## 10. 工作量（估算，不是承诺）

第 0 阶段 1–2 工程日，第 1 阶段 1–2，第 2 阶段 1–2，第 3 阶段 2–3，第 4 阶段 3–5，第 5 阶段 2–4，第 6 阶段 3–5，第 7 阶段 2–4，第 8 阶段 1–2，第 9 阶段 2–4（不含真实模型的等待时间），合计约 18–33 工程日。
