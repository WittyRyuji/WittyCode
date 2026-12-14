# Provider 与 Fusion 分层评估（含恢复根因、GPT 显示与错误定义）

> **历史评估，非现行规范。** [第八版计划](architecture-completion-plan.md)取代了本文的目录草案、恢复限制、权限和引导建议。六来源注册在 `core/provider/sources.py`，三个原生引擎共用 ACP；标题和旁路推理归 Harness。恢复要核对原始证据，不按旧表的角色范围排除 L1 检查席，也不因句柄丢失而重派。路径见[项目概况](project.md)，原个案与安装包须另验。

基线：`dev · 5cde312`（代码与 `5a5c5dc` 相同），2026-12-10。本文只做静态评估，加一次离线复现；没有改代码、没有读用户存档、没有调用真实模型。和 `docs/wittyharness-fusion-impact-assessment.md` 配合阅读：那份讲引擎身份与错误契约，本文补目录分层、Fusion 与 provider 的边界，并更正那份文档里关于恢复的一处约束（§5.1）。

## 0. 结论

1. **三点判断都成立。** `core/provider/` 下 Factory 的 5 个文件平铺在顶层，Grok 只有一个 478 行的单文件；`core/fusion/` 有 85 个文件平铺在一级目录，只有 `drive/` 一个子包。
2. **Fusion 只有一部分走了 provider 兼容层。** 自有循环的专家（Plan / API / Grok）经 `core/harness` 调 provider 适配器，这部分是通的。Devin 和 Factory 受控席位各自在 Fusion 里另写了一套会话传输；标题、讨论、取证、摘要这些侧请求直接用 ChatGPT Plan 的组包函数；另有 12 个 Fusion 文件直接依赖 `core.provider.openai`。
3. **有通用能力放错了位置。** `title.py` 承担所有会话的首条标题，`backends.py` 是全局的模型来源表，`summary.py` 是受控原生模型的摘要。它们都被 Fusion 以外的模块使用，却放在 `core/fusion/`。
4. **平铺是照设计稿做的。** `outputs/architecture/fusion-task-v1-design/` 的设计 HTML 列出 55 个 `core/fusion/` 路径，除 `drive/` 外全是平铺，包括 `acp.py`、`acp_server.py`、`factory_seat.py`、`title.py`、`summary.py`、`backends.py`。2026-12-06 又定了“文件名严格按设计 HTML”。所以重排的同时要改设计口径：文件名可以保留，路径进子包。
5. **原会话恢复失败的主根因已定位并离线复现。** L1 检查工单写出的专家记录 `role="main"`，被自己的 `FusionRegistry.from_json` 拒绝（§5.1）。

## 1. core/provider 现状

| 位置 | 文件（行数） | 实际职责 | 问题 |
|---|---|---|---|
| 顶层 | `errors.py`(99)、`inference.py`(278)、`sse.py`(23)、`model_discovery.py`(98) | 中立异常、请求信封、SSE 帧、并发读模型来源 | 位置合理，但中立异常 `InferenceError` 和中立 `build_request` 没被 API、Grok、Fusion 用起来 |
| 顶层 | `factory.py`(173)、`factory_engine.py`(118)、`factory_session.py`(786)、`factory_history.py`(78)、`factory_index.py`(79) | Factory CLI 发现与模型列表、JSON-RPC 客户端、引擎、会话、历史投影、本地索引 | **散在顶层，应进 `factory/`**；上下文窗口缺失也在这里（§1.3） |
| 顶层 | `grok.py`(478) | 设备码登录、令牌、模型列表、推理头、Responses 改写、订阅账号、错误改写 | **一个文件装了 6 种职责，应拆进 `grok/`**；`GrokError` 继承 OpenAI 的 `RequestNotSent` |
| 顶层 | `jsonrpc.py`(522)、`ordered_rpc.py`(124)、`process_errors.py`(43) | 原生 CLI 进程的 JSON-RPC 底座（ACP 和 Factory 共用） | `jsonrpc.py` 的说明写的是 `devin acp`，实际是公共底座；应归入原生公共子包 |
| 顶层 | `protection.py`(62) | Windows DPAPI | `core/extension/connector_auth.py` 也用，不属于 provider |
| `acp/` | 19 个文件 | Devin 后端 | 目录用的是协议名，后端名是 `devin`；`acp/side_policy.py` 是所有引擎共用的侧问题工具，放错了 |
| `api/` | 14 个文件 | API Provider（Anthropic / Bedrock / Chat Completions / Responses） | 结构合理；协议解码仍抛 `ChatGPTError` |
| `openai/` | 13 个文件 | ChatGPT Plan（OAuth、账号、模型目录、Responses）＋API Key 的 Responses 路线（`api_route.py`） | 目录名是厂商名，不是后端名；混放了 Plan 和 API Key 路线 |

### 1.1 建议目标结构（只移动，不改行为）

```text
core/provider/
  errors.py  inference.py  sse.py  model_discovery.py   中立公共
  native/    jsonrpc.py  ordered_rpc.py  process_errors.py
  api/       不变
  openai/    ChatGPT Plan（目录名待定，见 §8）
  devin/     现 acp/ 全部；fusion/acp.py 的传输部分并入
  factory/   discovery.py（原 factory.py 的 CLI 发现与模型目录）  client.py（FactoryClient / FactoryLink）
             engine.py  session.py  history.py  index.py；fusion/factory_guard.py 的传输部分并入
  grok/      auth.py（设备码与令牌） models.py  wire.py（推理头、Responses 改写、错误改写）
             subscription.py  errors.py
protection.py → core 下的公共位置
acp/side_policy.py → core/session（各引擎侧问题共用）
```

### 1.2 影响面（引用旧路径的文件数，core / desktop / tests / evals）

`core.provider.openai` 37 / 11 / 67 / 3；`core.provider.acp` 14 / 5 / 22 / 2；Factory 五个模块 3 / 1 / 7 / 0；`core.provider.grok` 1 / 4 / 3 / 1。`sandbox/mutate_*.py` 等变异脚本按模块路径和类名匹配，需要同步核对。

### 1.3 Factory 上下文窗口（随 `factory/` 重排一起修）

`factory_session.py` 从不给 `context.window` 赋值。`FactoryEngine.model_window()` 读 `droid.list_models` 条目里的 `contextWindow`，但协议 1.221.0（与 `.venv` 里 droid_sdk 0.5.0 的定义一致）的模型条目没有这个字段，用量通知里也没有。窗口只能按会话调用 `droid.get_context_stats` 取（结果里的 `limit`）。测试假对端 `tests/fake_fusion_factory.py` 自带 `contextWindow: 64000`，所以测试发现不了。Fusion 受控 Factory 席另有一套会话实现（§2），窗口要在收敛后的同一处取。修法见之前的方案：在建立或恢复会话后、每轮结束后、换模型后各取一次，失败就显示未知，假对端改成和真实协议一致。

## 2. Fusion 有没有走 provider 兼容层

| 路径 | 实现 | 是否经过 provider |
|---|---|---|
| 自有循环专家（Plan / API / Grok 工单） | `prepare_order` → `worker_order` → `core.harness.attempt` / `runtime` → provider 适配器 | 是 |
| Devin 受控席 | `fusion/acp.py`（987 行）自建 ACP 会话：`initialize`、`session/new`、`session/load`、`session/prompt`、`session/cancel`、`session/close`、`session/set_mode`、`session/set_config_option`、`session/request_permission`、`session/update`；第 639 行通过 provider 引擎的**私有属性** `engine._client_factory` 建连 | 否，与 `provider/acp` 的 rpc / session / turn 平行 |
| Factory 受控席 | `fusion/factory_guard.py`（692 行）直接 `FactoryClient(...)`，自发 `droid.initialize_session`、`droid.add_user_message`、`droid.interrupt_session`、`droid.list_tools`、`droid.list_mcp_servers`、`droid.request_permission`、`droid.ask_user`、`droid.session_notification` | 否，与 `provider/factory_session.py` 是两套会话实现 |
| 侧请求（标题、讨论、取证、摘要） | `title.py`、`debate_bridge.py`、`detail_seat.py` 用 `core.provider.openai.responses.build_request`（Plan 线路策略）给任何模型组包，再经 `fusion/summary.seat_stream` 分派 | 部分：线路选择是 Fusion 自己做的，组包借用 Plan 的函数 |
| 中立概念 | 12 个 Fusion 文件 import `core.provider.openai`：`ChatGPTError`、`RequestNotSent`、`split_speed_model`、`build_request`、`friendly_failure` | 依赖了具体厂商包，而不是中立层 |

反向依赖也要一起理清：`core/session` 直接引用 Fusion 内部模块（`conversation` → `native_seat` / `identity` / `title`；`model_engine` → `backends` / `expert_catalog`；`summary_source` → `backends` / `summary`；`turn_flow` → `recovery` / `recovery_decisions`；`observe` → `candidate`），`desktop/` 另有 12 个文件引用 `core.fusion.*`。

**结论：** 原生受控席位的传输应并入 `provider/devin`、`provider/factory`，对 Fusion 只暴露“受控原生执行器”这个中立接口。`acp_server.py`（给原生进程用的私有 MCP 工具桥和守卫）属于 Fusion 的工具暴露，可以留在 Fusion。侧请求改用中立 `inference.build_request`，再由 provider 按来源选线路。

## 3. 放在 Fusion 里的通用能力

| 文件 | 现在谁在用 | 建议 |
|---|---|---|
| `title.py`(262) | 所有会话的首条标题：`desktop/assembly.py`（`harness_title_request`）、`core/session/conversation.py`（`verify`）、`desktop/ui/session_owners.py`（`offer_unnamed`）；文件里还有 Factory 凭据快照 | 请求执行移到 `core/harness` 或 `core/session/title`（那里已有提示词和清洗），Fusion 只留预算和计量钩子 |
| `title_job.py`(77) | 只有 `agent_team` 用：每个 Main 回合预留一次命名 | 跟随 `title.py` 一起定去留；如果保留为 Fusion 专属，就归入 `team/` |
| `backends.py`(43) | 模型 ID 前缀到后端的表：17 个 Fusion 模块，加上 session / setting / evals 共 11 个外部文件 | 移到 `core/provider`，作为来源注册表 |
| `summary.py`(159) | 受控原生模型的摘要流：`core/session/summary_source.py`、`desktop/setting/backends.py` | 和 `core/harness/native_summary.py` 合并，传输部分进 provider |
| `native_seat.py`、`factory_seat.py`、`acp.py`、`factory_guard.py` | 自有会话托管受控原生主模型或席位 | 传输进 provider，见 §2 |
| `aa_catalog.py`、`cognition_benchmark.py`、`profiles.py`、`profile_refresh.py` | 外部基准数据，只给 Fusion 选席用（evals 也读 `profiles`） | 留在 Fusion，归入 `reference/` |

## 4. core/fusion 逐文件分析（85 个顶层文件，另有 `drive/` 6 个）

“建议归属”是目标子包。标 ★ 的是设计 HTML 点名的文件，文件名保留。

| 文件 | 行数 | 现职责 | 建议归属 | 备注 |
|---|---:|---|---|---|
| `__init__.py` | 1 | 包 | 保留 | 可作为对 session / desktop 的窄门面 |
| `assembly.py` ★ | 208 | 构造并关闭一个会话的 Fusion 组件 | `team/` | 与 `agent_team`、`main_orders` 互相 import；`_retain_task` 丢 `enabled=False`（§5.1） |
| `agent_team.py` ★ | 411 | 开关团队、持有策略、换主模型 | `team/` | 与 `assembly` 互相 import |
| `agent_model_selection.py` ★ | 50 | 单会话更换主模型 | `team/` | |
| `team_edits.py` | 139 | 应用用户的团队修改 | `team/` | |
| `continuity.py` | 84 | 跨绑定保留团队账本和专家用量 | `team/` | |
| `registry.py` ★ | 971 | 会话级策略和专家工作的持久归属 | `team/` | **P0：第 732 行拒绝合法的 `role="main"`**（§5.1） |
| `policy.py` | 142 | 席位校验和执行上限；`FusionError` 定义 | `team/` | 错误类型应移到 `errors.py`（§5.3） |
| `expert.py` ★ | 187 | 已分配的专家记录 | `team/` | |
| `expert_view.py` | 76 | 专家记录和其控制器的展示 | `team/` | |
| `preferences.py` | 26 | 读取调用方给的模型池 | `team/` | |
| `reasoning.py` ★ | 62 | 角色和模型的推理档位覆盖 | `team/` | 依赖 `openai.models.split_speed_model` |
| `gates.py` ★ | 61 | 可独立回退的阶段开关 | `team/` | |
| `expert_catalog.py` ★ | 810 | 版本化专家目录和运行时身份交接 | `catalog/` | `core/session/model_engine.py` 直接引用 |
| `catalog_storage.py` | 244 | 专家目录的 SQLite 索引和 Markdown 文件 | `catalog/` | |
| `identity.py` ★ | 248 | Fusion 身份和本地覆盖 | `catalog/` | `core/session/conversation.py` 直接引用 |
| `inject.py` ★ | 219 | 构造专家初始上下文 | `context/` | |
| `first_pack.py` | 89 | 冻结专家的首包校验 | `context/` | |
| `map.py` ★ | 732 | 项目地图草稿、表示和编辑事务 | `context/` | |
| `router.py` ★ | 588 | 把工作路由到席位、绑定 Main 的主题声明 | `routing/` | 被 11 个模块引用；`except ChatGPTError` 回滚派工 |
| `model_selection.py` ★ | 310 | 确定性的席位和模型选择 | `routing/` | 依赖 `split_speed_model` |
| `review_seat.py` | 119 | 选检查席：不用作者的模型，优先不同厂商 | `routing/` | |
| `profiles.py` ★ | 337 | 本地模型参考分和价格 | `reference/` | |
| `profile_refresh.py` | 44 | 批量刷新参考数据 | `reference/` | |
| `aa_catalog.py` ★ | 317 | Artificial Analysis 公开榜单 | `reference/` | 有 HTTP |
| `cognition_benchmark.py` ★ | 86 | Cognition 公开测量值 | `reference/` | |
| `planning.py` ★ | 280 | V3 规划事实契约 | `plan/` | |
| `plan_init.py` ★ | 298 | 初始化或修订计划 | `plan/` | 与 `protocol` 互相 import |
| `plan_join.py` ★ | 20 | 把入队任务挂到计划上 | `plan/` | |
| `plan_graph.py` | 194 | 由交付物契约推出依赖 | `plan/` | |
| `plan_complexity.py` | 111 | 计划范围和复杂度 | `plan/` | |
| `verification_case.py` ★ | 508 | 冻结单元快照和执行游标 | `plan/` | 与 `recovery_ledger` 互相 import |
| `protocol.py` ★ | 164 | V1.2 六个接口的入口和回执 | `task/` | 与 5 个 `task_*` / `resume` / `plan_init` 互相 import，共享类型应拆出 |
| `job_store.py` | 311 | 计划成员、入队票据、正式回合存储 | `task/` | 被 20 个模块引用；与 `task_push` 互相 import |
| `task_join.py` ★ | 64 | 入队，不含授权 | `task/` | |
| `task_push.py` ★ | 304 | 每个入队批次只发一次启动 | `task/` | |
| `task_get_result.py` ★ | 154 | 读取并结算正式结果 | `task/` | |
| `task_assemble.py` ★ | 216 | 组装工单包和 Main 的团队上下文 | `task/` | |
| `task_budget.py` ★ | 181 | 估算剩余资源 | `task/` | |
| `authorize.py` ★ | 94 | 就绪、依赖证据和固定授权检查 | `task/` | |
| `prepare_order.py` | 261 | 准备私有工人并格式化结果 | `task/` | 按 `SEAT_ROLE` 写出 `role="main"` |
| `worker_order.py` | 143 | 把工单绑到工人会话 | `task/` | |
| `session_driver.py` | 248 | 把 V1.2 交付绑到 Harness 会话尝试 | `task/` | |
| `work_policy.py` | 233 | 按策略估算和授权工单 | `task/` | 用中立 `inference.build_request`，可作为侧请求的参照 |
| `write_scope.py` | 42 | 写范围的规范化 | `task/` | |
| `order_checkpoint.py` | 78 | 可续工单边界的校验 | `task/` | |
| `order_evidence.py` | 82 | 工人尝试的事实投影成正式结果 | `task/` | |
| `contract_receipts.py` | 131 | 依赖绑定到交付版本和检查结果 | `task/` | |
| `checks.py` | 269 | Runner / QualitySampler 检查 | `check/` | 候选池含 `("L1", policy.main)` |
| `check_verdict.py` | 76 | 读取检查结论 | `check/` | |
| `review.py` ★ | 183 | 交付前的验证计划 | `check/` | |
| `artifacts.py` | 124 | 只检查点名的交付和回执 | `check/` | |
| `main_orders.py` | 133 | 运行时驱动、每个 Main 回合的通知收件箱 | `turn/` | |
| `main_turn.py` | 95 | 把已提交通知送到订阅的 Main 回合 | `turn/` | 文件头 Info 照抄了 `main_orders`，内容不符 |
| `turn_flow.py` | 283 | 把证据和冻结范围绑到一个 Main 回合 | `turn/` | |
| `turn_finish.py` | 76 | 送达通知后放出 Main 回答 | `turn/` | |
| `turn_tools.py` | 156 | 把工单、Drive、讨论工具绑到 Main 的 harness | `turn/` | |
| `candidate.py` ★ | 147 | Main 回答在回合结束前作为内部候选 | `turn/` | `core/session/observe.py` 直接引用 |
| `tools.py` ★ | 55 | Fusion 工具名和声明 | `tool/` | 工具相关分散在 4 个文件 |
| `tool_contract.py` | 315 | 工具 schema 和固定规则 | `tool/` | |
| `work_order_tools.py` | 138 | 工单签名给模型和原生传输 | `tool/` | |
| `step_budget.py` ★ | 225 | 委派的步数预算 | `budget/` | |
| `case_budget.py` | 148 | 已记录用量和剩余额度 | `budget/` | |
| `metrics.py` ★ | 512 | 任务级计数和测量 | `budget/` | |
| `observer.py` ★ | 240 | Observer 事实和判断 | `budget/` | **生产代码没有引用，只有测试在用** |
| `recovery.py` ★ | 183 | 识别原始简单任务；`restore_registry` | `recovery/` | 恢复校验入口 |
| `recovery_decisions.py` | 261 | 恢复决定绑定到计划 | `recovery/` | `core/session/turn_flow.py` 直接引用 |
| `recovery_ledger.py` | 193 | 校验保留的授权和游标 | `recovery/` | |
| `resume.py` ★ | 198 | 续接计划或暂停的任务 | `recovery/` | 与 `protocol` 互相 import |
| `manual_resume.py` | 141 | 显式“继续”请求 | `recovery/` | |
| `checkpoint_evidence.py` | 189 | 中断阶段的证据对账 | `recovery/` | **生产代码没有引用，只有测试在用** |
| `debate.py` ★ | 218 | 讨论 | `discussion/` | 文件说明是占位文字 |
| `debate_bridge.py` ★ | 509 | 讨论席请求 | `discussion/` | 回执里写出 `ChatGPTError` 类名 |
| `detail_dispatch.py` | 309 | Main 的只读取证问题分派 | `discussion/` | 捕获所有异常后写出类名 |
| `detail_seat.py` | 215 | 一次受限的取证 | `discussion/` | 漏捕推理异常；裸 `json.loads`；禁读所有以点开头的路径（§6） |
| `detail_evidence.py` | 58 | 引证核对 | `discussion/` | |
| `acp.py` ★ | 987 | Devin 受控执行 | 传输进 `provider/devin`，守卫留 `native/` | 用私有 `_client_factory` |
| `acp_server.py` ★ | 176 | 原生进程的私有 MCP 工具桥 | `native/` | Devin 和 Factory 共用 |
| `factory_guard.py` | 692 | Factory 受控单回合传输 | 传输进 `provider/factory`，守卫留 `native/` | 第二套 Factory 会话 |
| `factory_seat.py` ★ | 185 | Factory 受控席 | `native/` | 抛 `ChatGPTError(code="stream")` 等 |
| `native_seat.py` | 73 | 受控席绑定的原生适配器 | `native/` | `core/session/conversation.py` 直接引用 |
| `summary.py` ★ | 159 | 受控原生摘要流 | 移出（§3） | |
| `title.py` ★ | 262 | 全部会话的首条标题 | 移出（§3） | |
| `title_job.py` | 77 | 命名尝试预留 | 随 `title.py` 定 | |
| `backends.py` ★ | 43 | 模型来源前缀表 | 移到 provider（§3） | |
| `drive/`（6 个） | — | Fusion Drive | 保留 | 已是子包 |

**其他结构问题：**
- 10 组互相 import：`agent_team`↔`assembly`、`assembly`↔`main_orders`、`job_store`↔`task_push`、`plan_init`↔`protocol`、`protocol`↔`resume`、`protocol`↔`task_budget`、`protocol`↔`task_get_result`、`protocol`↔`task_push`、`protocol`↔`task_join`、`recovery_ledger`↔`verification_case`。
- `observer.py`、`checkpoint_evidence.py` 只有测试在引用：是没接线，还是已废弃，需要确认。
- 设计 HTML 里还列了 `allocation.py`、`dispatch.py`、`main_journal.py`、`review_policy.py`、`runtime.py`，代码里都没有。其中 `runtime.py` 已按决定删除；其余几个要回头核对设计是否已过时。

## 5. 早前遗漏的三件事

### 5.1 Fusion 恢复失败的定位

**根因 A（P0，代码确定，已离线复现）：L1 检查工单的读写不对称。**
- 写入端：`checks.py:131–162` 的检查席候选池包含 `("L1", policy.main)`；`prepare_order.py:166–185` 用 `router.py:149` 的 `SEAT_ROLE` 得到 `role="main"`；`policy.py:92–100` 的 `allows_order` 放行 `seat="L1"、role="main"、model=main`；`registry.assign_workstream` 记下这条专家记录并写进 `saved.fusion["agents"]`。
- 读取端：`registry.py:732` 在 `from_json` 里写死 `role not in ("worker", "light")`，抛 `FusionError("The expert record is invalid.")`。`core/session/service.py:298–301` 再把它包成截图里那句“Fusion 状态损坏或主模型不一致”。
- 复现：用项目虚拟环境，经托管测试入口离线运行。`assign_workstream(..., "main", seat="L1", stage="work_order")` 之后 `to_json()` 得到 `role="main"`、`seat="L1"`，再 `from_json()` 抛出 `The expert record is invalid.`。
- 修正方向：读取端对 `stage="work_order"`、`seat="L1"`、无计划的记录放行 `role="main"`，退役记录也要放行（换主模型后 `agent_team.py:345–357` 会把旧 L1 检查专家标为 retired）。`desktop/frontend/types.ts:267` 的 `fusionRole` 补上 `"main"`。补“L1 检查工单落盘 → 新进程重开 → 续发”的回归测试。
- **它是不是截图会话的原因：** 需要只读核对那份存档的 `fusion.agents` 里有没有这种记录，目前没有核对。

**根因 B（代码成立，未复现）：** `assembly.py:149–151` 的 `_retain_task` 直接用 `registry.to_json()` 覆盖 `saved.fusion`，不像 `_capture` 那样在团队暂停时保留 `enabled=False`。暂停后如果还有任务记录写回，重开时会按默认 `enabled=True` 比对主模型，就会报“主模型不一致”。

**诊断缺失：** 恢复链上 `restore_registry`、`Policy.from_json`、`FusionRegistry.from_json`、`verification_case.restore` 等有数十处 `FusionError`，被 `service.py:298–301` 统一吞掉，没有日志；服务端只回传文字（`desktop/ui/service.py:158–164`）；Python 日志只写 stderr，Electron 用 `child.stderr.resume()` 丢弃。打包版事后查不到具体原因，需要带原因码的脱敏诊断。

**界面：** `desktop/ui/session_presentation.py:255–270` 的 `shows_fusion` 没有处理 DEAD 状态，恢复失败后会话的 WittyFusion 标记会消失。

**对上一份文档的更正：** `docs/wittyharness-fusion-impact-assessment.md` §3 第一行写的“不放宽拒绝条件”，对这类合法记录是错的。正确的约束是：合法记录必须能恢复，只对真正损坏的存档精确拒绝，并且保持原字节不变。之前对那份文档的核验也漏了这一处，以及 `desktop/frontend/page/` 目录（见 §6）。

### 5.2 GPT / ChatGPT 显示错位（汇总）

| 位置 | 现象 |
|---|---|
| `Composer.tsx:347、524` | 受控原生主模型或来源未知时显示 “Using ChatGPT Plan” |
| `core/session/conversation.py:658` | 提问卡：模型 ID 不以 `api:` 开头一律写 “ChatGPT Plan” |
| `Prompts.tsx:10、58` | 找不到模型时按引擎回退成 “ChatGPT Plan” |
| `desktop/frontend/src/lib/models.ts:8` | 自有引擎的引擎名就叫 “ChatGPT Plan” |
| `desktop/setting/model_handoff.py:39、175` | 已删除的 API 模型交接时没有来源，分割线写 “ChatGPT Plan” |
| `core/session/conversation.py:650` | 空文本 PDF 在任何模型下都提示 “ChatGPT 只能读 PDF 里的文字” |
| `core/importer/workflow.py:272、315`、`ImportWizard.tsx:178、260` | 导入写死 “ChatGPT Plan 的会话” |
| `desktop/ui/sidebar_listings.py:207–209` | 跨引擎替换刚提交时把头行设成 `fusion=False` |
| `session_presentation.py:255–270` | DEAD 状态丢失 WittyFusion 标记 |
| `debate_bridge.py`、`detail_dispatch.py:253–254`、`title.py:227` | 回执和日志写出 `ChatGPTError` 类名 |
| `core/session/{service,model_engine,indexed_store,conversation}.py` | 日志器名是 `desktop.chatgpt`；`turn_execution.py:442、454` 写 “a ChatGPT turn failed” |

原则：只有确认来源是 GPT Plan 才显示 Plan；会话引擎显示 WittyHarness，团队模式显示 WittyFusion；来源未知就显示未知。

### 5.3 错误定义（目标分类）

| 领域 | 现在 | 目标 |
|---|---|---|
| 供应商推理（Plan / API / Grok 的 HTTP 和流） | `ChatGPTError` / `RequestNotSent`（`openai.errors`）；`GrokError(RequestNotSent)` | 中立 `InferenceError` 和中立 `RequestNotSent` 放在 `core/provider/errors.py`；各供应商只加细节子类 |
| ChatGPT 登录（OAuth） | `AuthError`、`PlanNotEnabled`；`_SIGN_IN_TEXTS` 对任何 `ChatGPTError` 的 code 生效 | 留在 `provider/openai`；登录文案只对登录流的错误生效 |
| Grok 设备登录 | `GrokError` | `provider/grok/errors.py` |
| 受控原生席（Devin / Factory） | `ChatGPTError(code="fusion_acp*" / "fusion_factory*" / "stream")` | 原生执行错误，带派发阶段：未发送、已发送后中断、无报告 |
| Fusion 领域（恢复、派工、团队） | `FusionError`（在 `policy.py`）；恢复时被包成 `ChatGPTError(code="fusion")` | `WittyFusionError` / `WittyFusionRestoreError`，带 `reason_code` 和阶段 |
| 本地会话存储（检查点、锁、归档、存档缺失） | `ChatGPTError(code="checkpoint" / "session_in_use" / "archive" / "missing_session")` | 会话存储错误，放在 `core/session` |
| 展示 | `desktop/ui/errors.py`：所有 `ChatGPTError` 都走 `plan_failure` | 按领域分派，页面显示短原因码 |

抛出端和捕获端必须在同一批里切换：`turn_execution.fail`、`router._commit`、`session/turn_flow`、`detail_dispatch`、`debate_bridge`、`title`、`desktop/ui/errors.py`，以及 `evals/runner.py` 和 `sandbox/mutate_*.py`。

## 6. 与 Carbon 独立审查的交叉核对

审查原件：`outputs/wittyharness-fusion-audit-2026-12-10.pdf`（不进库）。

| Carbon 的结论 | 核对结果 |
|---|---|
| `registry.py:732` 拒绝 L1 检查记录，是截图报错的确定性缺陷 | 代码成立，已离线复现；是否就是原会话的原因，还要只读核对存档 |
| `_retain_task` 丢 `enabled=False` | 代码成立，未复现 |
| 恢复错误没有日志、没有原因码 | 成立 |
| `shows_fusion` 在 DEAD 状态丢标记；`_include_linked` 把头行设成 `fusion=False` | 成立 |
| Astra 文档扫描漏了 `desktop/frontend/page/`（`reducer.ts:122` 的 `ALL_ENGINES`） | 成立；目录里有 6 个 `.ts` 文件，Carbon 写的是 7 个 |
| 附录漏了 `ImportWizard.tsx`、`side_request.py`、`indexed_store.py`；`types.ts:267` 缺 `"main"` | 成立 |
| `detail_seat.py` 漏捕推理异常、裸 `json.loads`、禁读点开头路径 | 成立：`JSONDecodeError` 被外层的 `ValueError` 捕获后直接退出 8 步循环，返回 “Investigation unavailable (JSONDecodeError)”，和之前看到的 `get_detail` 失败一致；`.github`、`.gitignore`、`.witty_map.md` 都读不了 |
| API 流内错误码撞上 `timeout` / `busy` / `storage` / `cancelled` 会提示 ChatGPT 登录 | 成立 |
| 工作树里有未跟踪的 `.witty_map*`、`budget_review_flow.md` 和 `.lnk` | 成立，提交前要避开 |

Carbon 没有提到、本次补充的问题：`desktop/ui/session_tabs.py`、`desktop/sidebar.py` 按 `ROW_PREFIXES` 反查引擎；Factory 上下文窗口；Fusion 里另写的原生传输和私有属性访问；两个只有测试引用的模块；10 组互相 import；设计 HTML 规定了平铺路径。

## 7. 建议顺序（依赖关系）

1. **P0 恢复（可以单独先做）：** `registry` 读写对称、`types.ts`、`_retain_task`、DEAD 标记、恢复原因码和脱敏诊断，加上重开续发的回归测试。它不依赖目录重排。
2. **定目录和命名口径（§8），同步改设计 HTML。**
3. **provider 重排：** `factory/`、`grok/`、`devin/`、`native/`、公共件。纯移动，不改行为；每批改完全部引用方，跑全量测试。
4. **原生受控席收敛到 provider：** Devin 和 Factory 各只保留一套会话实现，Fusion 通过中立接口调用；Factory 上下文窗口在这一步修。
5. **Fusion 子包化：** 按 §4 分组，`title` / `backends` / `summary` 移出，拆掉互相 import，确认两个只有测试引用的模块，给 session / desktop 提供窄门面。
6. **错误契约和 WittyHarness 身份：** 按上一份文档的 A / B / C / V 执行，带上 §5.1 的更正和 §6 的补漏。

第 3、5 步是机械移动，风险在引用面（§1.2；`core.fusion.*` 被 core 67、desktop 12、tests 78、evals 4 个文件引用）。第 4 步改的是行为，必须用真实 Devin / Factory 验证。

## 8. 待决问题

1. Plan 后端目录名：保留 `openai/`，还是改成 `chatgpt/` 或 `plan/`？API Key 的 Responses 路线（`api_route.py`）是否移到 `api/`？
2. `acp/` 是否改名为 `devin/`？
3. 是否允许把设计 HTML 的路径口径改成子包（文件名保留）？
4. 移动时要不要留临时的转发模块？不留的话每批要一次改完所有引用。
5. P0 恢复修正是否先单独做？
6. 是否允许只读核对原会话存档里的 `fusion.agents`，确认根因 A？
