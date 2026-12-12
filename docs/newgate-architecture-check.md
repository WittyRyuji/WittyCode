# 第一阶段：架构与 Electron 源码验收

以独立设计图的 F1.01–F1.14 为准。本表区分生产调用、已观察的行为和剩余差距；不把行数、测试总数或假对端当成真实服务验收。

| 项 | 实际入口 → 所有者 | 核对点（测试文件在 `tests/`） |
| --- | --- | --- |
| F1.01 装配 | `desktop/assembly.py` → 具名 `CommandBridge`、`PageBootstrap`、`ServiceLifetime` | `test_desktop_command_bridge.py`、`test_desktop_lifetime.py`：接入页面不提交提示，退出后迟到的首屏不返回成功；多个退出调用只关闭一次引擎。 |
| F1.02 项目/侧栏 | `desktop/ui/panel/project_panel.py` → `workspace/project.py`；`desktop/sidebar.py` 消费显示行 | `test_workspace_project.py`、`test_app_project_order.py`：移除登记不删项目；侧栏排序不改变会话身份。 |
| F1.03 会话 | `SessionLifetime`、`OwnedSessions`、`Replacement` → 归档、重开与候选提交 | `test_session_lifetime.py`、`test_session_replacement.py`：历史和用量在绑定提交时一起接管，不需要页面回调补写。 |
| F1.04 回合 | Composer → Prompt → `SessionOutbox` / `TurnDispatch` → Harness | `test_submitted_turn_isolation.py`、`test_session_delivery.py`：旧流、旧速度查询、旧目标回调不能更新新绑定；静默 EOF 不重发。 |
| F1.05 页面 | `desktop/frontend/page` 持有状态合同、首屏事件交付、归约、分页与导航；`store.ts` 只组装选中的动作集 | `page-startup.test.mjs`：快照前缓存会话增量，断线、拒收后丢弃迟到的快照及增量，窗口仍可关闭。`test_shell.py`：生产窗口缺 preload 只报错；显式预览无桥也能用演示数据发送。`test_app_turn_window_e2e.py` 实测首开 96–100、空闲无正文读、向上再读 91–95。 |
| F1.06 账号/模型 | `core/provider` 管认证和发现；`openai/{directory,plan_transport}.py` 不创建会话 | `test_chatgpt_engine.py`、`test_app_speed_options.py`、`test_fusion_backend_contract.py`：过期目录不授权速度档；非套餐模型按实际后端查能力。 |
| F1.07 换绑 | `core/harness/{backend_change,switcher}.py` → `core/session/replacement.py` | `test_backend_switcher.py`、`test_session_replacement.py`：候选失败或失去原绑定时不发布，不改原账本。 |
| F1.08 团队 | `core/fusion/task/protocol.py` → 六个操作；`SessionDriver` 绑定已有执行器 | `test_fusion_protocol.py`、`test_fusion_session_driver.py`：查询不启动。`plan_join` 在内部使用；`recovery/restore.py` 中旧委派的字面量用来识别存档回执，不是工具注册。此处不验算法。 |
| F1.09 文件 | `desktop/ui/media/file_panel.py` 用户预览；`core/prompt` 附件；`core/tool` 工作区读写 | `test_app_files.py`、`test_attachments.py` 和 Electron 预览用例分开验证。 |
| F1.10 设置 | `desktop/setting/preferences.py` 写配置，`engine_values.py` 在装配时为三种引擎提供各自的只读值 | `test_profile_data_layout.py`：生产引擎能看到后续设置变更，不能写回字段、修改团队席位列表或访问其他后端的路径和界面偏好；`test_desktop_preferences.py` 验证持久化。 |
| F1.11 扩展 | `core/extension` 的发现、清单、主机和 Hook；桌面面板编辑配置 | `test_connections.py`、`test_app_connections_e2e.py`；扩展声明不代替工具授权。 |
| F1.12 导入 | `core/importer` 协调候选；`core/{session,memory}/import_target.py` 持有各自写端 | `test_import_destinations.py`、`test_app_import.py` 区分预览、确认和撤销。 |
| F1.13 记忆 | `SessionCuration` 消费已结算会话，`TurnCapture` 每个逻辑会话只观察一次；桌面负责复核展示 | `test_app_memory_curate.py`、`test_app_api.py`：没有合适的旁路不借另一种后端；Fusion 回合不另开无预算请求。 |
| F1.14 宿主 | `desktop/ui` 的 Electron 主进程、preload、私有 stdio 与音频；关闭页不回退到旧宿主 | `scripts/check_no_qt.py` 在独立解释器确认四种 Qt 绑定和 qasync 均不存在，再串行跑真窗用例，包括发送、流式、取消、历史、设置、预览、退出。 |

## 原 15 个长文件的核对基准

基准是 `da03127` 中 `test_code_conventions.py` 的 `PENDING_SPLIT`，不是从当前最大的文件倒推。现在实现文件检查统一上限，没有这 15 项的豁免。以下列出分开的职责，而非只列新路径：

- `app_core`、`fusion/runtime`、`session/conversation`、`session/turn/flow`：桌面装配和显示 / 工单驱动、授权与结果 / 会话状态与记录 / 单次投递、结算与中断。
- `providers`、`devin/controller`、`factory`：配置存储、模型发现和各线协议 / ACP 会话、事件、交互、恢复 / 原生引擎、运行会话、离线索引和历史。
- `session/archive`、`transcript`：归档卷、清单、索引、事务与计量 / 正文块、回合状态与转录投影。
- `harness/fs_tools`、`harness/permissions`：只读搜索与写入操作 / 路径范围、权限判决与实际工具调用。
- `fusion/registry`、`fusion/verification_case`、`fusion/expert_catalog`：恢复账本与冻结绑定 / 阶段证据、预算与正式结果 / 目录存储、身份与运行会话。
- `connections`：来源、扩展清单、连接器身份验证、MCP 运行与会话 Hook。

**第一阶段验收（合成）：** F1.05 的生产/预览分流已在无 Qt 真窗复验。F1.08 核对到生产 `bind_main` 只向 V1.2 分派工单；`bind_main_journal` 是无生产调用者的旧副作用回执绑定，不是派工口。F1.10 已在生产装配验证只读配置边界。静态复核启动入口、产品源码、依赖清单和构建脚本，没有 Qt、qasync 或 WebChannel 引用。

`test_app_source_entry_e2e.py` 还在无 Qt 解释器实际运行 `python -m desktop`：真实主进程、preload、私有 Python 子进程、生产装配和构建页面，只把模型端指向本机合成 HTTP。页面观察到回复并结束发送后才登记见证目录，检查恰好一个对话请求及整条进程链正常退出。这项与注入后端的 185 项真窗回归分开运行。到这里仅签架构阶段；模块合同、单模型矩阵、分层工单及真实验证不据此通过。

## 对齐设计 HTML 的目标文件（2026-12-06）

用户定：HTML 写明的文件名照写，HTML 没写名字的解耦文件按职责归属；`docs/`、`scripts/`、`fixtures/`、`spikes/` 与 `tests/`、`evals/` 一样保留复数。

| 设计要求 | 现在的所有者 |
| --- | --- |
| AppCore 不保留（F1） | `desktop/app_core.py` 已删除。`desktop/assembly.py` 只装配面板和命令桥，返回只列出所有者、按序关闭的 `Desktop`；会话的各个所有者由 `core/session/service.py` 的 `SessionService` 构建。 |
| FusionRuntime 按 F7 拆分 | `core/fusion/runtime.py` 已删除。F7.01 `team/gates.py`（`TeamGates`）、F7.02 `budget/metrics.py`、F7.03 `team/expert.py`（`ExpertDirectory`）、F7.05/13 `routing/router.py`、F7.06 `check/review.py`、F7.07 `drive/drive_io.py`、F7.08 `context/map.py`、F7.09 `task/task_assemble.py`、F7.10 `core/harness/rating.py`（`RecordRatings`）、F7.11 `task/task_budget.py`（`TeamBudget`）、F7.12 `team/agent_team.py`（`TeamSettings`）与 `team/agent_model_selection.py`、F7.13 实例绑定 `core/harness/binding.py`、F7.14 检查点 `core/harness/checkpoint.py`、F7.16 `team/assembly.py`（`FusionTeam`）。没有生产调用的主代理恢复日志、`_commit_evidence`、`_actual_model` 连同只为它们存在的测试删除（G5）。 |
| 授权归 Harness（F5.07、F6.04） | `core/tool/permissions.py` 移为 `core/harness/permissions.py`；工具审批等待 `ToolApprovals` 也在此，模型提问 `TurnQuestions` 在 `core/session/service.py`。 |
| 首次投递与发前检查点（F5.09/12） | `core/session/turn_dispatch.py` 移为 `core/harness/checkpoint.py`，另含状态事务用的 `StateCheckpoint`。 |
| 用量累计（F5.10、F6.05、F8.04） | `core/session/token_count.py`（原 `tokens`、`usage`、`turn_meter`）。 |
| Prompt 输入/输出（F8.10） | `core/prompt/input.py`（用户消息及其存档形态）、`core/prompt/output.py`（助手条目、共用工具名、命令结果）。 |
| 导入转换 | `core/importer/convert.py`（原 `split.py` 加上 `Builder` 与工具行）。 |
| ACP 连接与整轮（F8.06、F8.08） | `core/provider/acp/rpc.py`（原 `routing.py`、`warm.py`）、`core/provider/acp/turn.py`（原 `prompt_delivery.py`）。 |
| 目录 | React 页面工程在 `desktop/frontend/`；`desktop/asset/`；工程样例在 `dev-tool/`；受管测试运行器在 `core/test_runs.py`，`desktop/` 下不再有 `core/`。 |

**尚未完全对齐（如实记录）：**

- 会话句柄（F5.01/F5.02、F8.01/F8.03，2026-12-07 起）：两种引擎的会话都是 `core/session/handle.py` 的 `SessionHandle`（监听、后台任务、忙/开/被挤出、标题，以及经各自 `lifecycle` 的打开、关闭、重连和放弃），中立、不导入自有循环。状态迁移在 `core/session/lifecycle.py`（`HandleLifecycle`）；自有循环的步骤在 `core/session/service.py`（`SessionLifecycle`），ACP 的步骤在 `core/provider/acp/rpc.py`（`NativeLifecycle`：session/new、session/load、停放后恢复、设置、关闭、断线与重连）。HTML 的 F5/F8 归属已按此改写并重新生成。
- `DevinController`（749 → 354 行）只剩 ACP 特有的字段、读数和一行入口；一轮原生回合及追加、停止归 `core/provider/acp/turn.py`（`NativeTurns`），停放与唤醒归 `engine.py`（`WarmConnection`）。`HarnessSession`（811 → 679 行）的计划模式归 `core/session/plan_mode.py`（`PlanMode`）；它仍是自有循环的会话记录、设置、工具与 Fusion 入口。`tests/test_acp_headless.py` 的隔离合同保持不变并通过。
- 桌面装配：`desktop/assembly.py`（842 → 420 行）只留组合根（`Desktop` 及关闭顺序、`assemble_desktop`、`make_core`）；生产引擎在 `desktop/setting/backends.py`，会话所有者在 `desktop/ui/service/session_owners.py`，页面面板与命令桥在 `desktop/ui/service/page_wiring.py`，记忆整理与导入在 `desktop/ui/service/memory_wiring.py`。HTML 的 assembly 节点已同步。
- `desktop/sandbox/` 的最终位置 HTML 写明另行评审，未动。原在 `desktop/` 根下的导入、记忆面板与错误文案已归 `desktop/ui/`，官方技能与受管测试提示归 `desktop/setting/`。
- 页面工程的构建与检查已分开：`desktop/frontend/build/` 只放构建工具，`desktop/frontend/check/` 放单元测试、页面检查和截图；`npm run build` 只构建，`npm run check` 做类型检查和单元测试，`npm run check:page` 做构建后的页面检查。

验证：托管 Python 非整机 5479 过、14 跳；无 Qt 真窗 186 过；前端类型检查、构建、单测 186 过，页面检查三项通过；Ruff 检查与格式通过。

## 真实验证记录：原标准与新口径分列（2026-12-06）

总账 `sandbox/live-work-order-budget.sqlite` 期初 1,000,000，上一轮结束累计 1,508,185，硬上限 1000 万，未重置、未放宽。本轮针对 ACP 回合/停放/关闭与自有会话生命周期的改动，按原场景、原模型复跑第三阶段 Devin SWE 2.1 与套餐 Luna 6，两项通过，累计 1,556,761。

| 阶段与场景 | 原标准（计划只能有被派发的那一个任务） | 新口径（允许从未入队、派发或读取的计划内任务） |
| --- | --- | --- |
| 第四阶段 `explicit` | 通过 | 不涉及 |
| 第四阶段 `natural` 第 1 次 | 未通过：计划拆出核对任务并派给第二位专家 | 未通过：第二次派工两种口径都不接受 |
| 第四阶段 `natural` 第 2 次 | 未通过：计划里多一个始终 planned 的核对任务 | 未验证：该次在新口径加入前判定，工作目录已由运行器清理，没有复判 |
| 第四阶段 `natural` 第 3 次 | 通过：计划只有一个任务 | 通过 |
| 第五阶段 `--policies`（三开关全开） | 通过：单模型池，一次派工，正式结果匹配 | 不涉及 |

单列：第五阶段真实运行中 Adaptive 的步数停点与续作没有触发，这一项**未验证**；本地合成测试覆盖它，真实复验需要能稳定触发停点的场景，未扩大测试范围去构造。

`evals/live_work_order` 的证据检查默认恢复为原标准；新口径只在显式加 `--allow-idle-plan-tasks` 时判定，并在结果里与原标准分开记录，等用户确认是否接受。

## Fusion/Adaptive 真实矩阵（2026-12-06 夜）

范围：Plan Luna 6、Devin SWE 2.1、DeepSeek Flash、经 Anthropic Messages 中转的 Sonnet 5.5；Grok 暂缓，Factory 跳过。入口 `python -m evals.live_fusion_pairs --group <组>`，合成一半在 `tests/test_fusion_pair_matrix.py`（8 组全过，所有闸门按产品默认全开；合成通过不算真实通过）。每组同一短任务：Main 用工单把 `evidence.txt` 里的随机代号写进 `notes/status.txt`；选席、结果评审和 Adaptive 全开。判定只看工单库、存档和文件：一个专家绑定、每个派发的 run 都已结算且被 Main 读到、评审通过（结果为 completed）、选中的席位在候选池里（有画像时必须是画像应选的那个）、代号写对；Adaptive 组还要求先停在步数额度、从检查点续跑后完成。

上次第五阶段只有一个候选，是因为那次策略把 Luna 同时设成 Main、唯一的 L2 和 L3，池子里本来就只有它。候选的排除规则：不在引擎目录里的模型、该角色不支持所配推理档的模型、没有供应商规格的 API 模型都不进候选；只看该席位自己配置的池（L2 没有可用候选才落到 L3）；按偏好用画像的分数/成本排序，缺画像时按配置顺序；实际模型相同的只留一个。起草计划只能由本会话能直接请求的 L1 或 L2 来做（Devin、Factory 自带循环，两边都是它们时 plan_init 返回 409）。Adaptive 的步数停点只发生在自有循环的专家上（停点在 step_limit 处取检查点），Devin 专家自己跑整轮，没有这个停点，所以 Adaptive 组用自有循环专家。

| 组 | 主（Main） | 候选 → 选中 | 停点/续跑 | 结果 | Token（HTTP + Devin） |
| --- | --- | --- | --- | --- | --- |
| pair-plan-devin | Luna 6 | Devin → Devin（L2） | 无 | 通过 | 40,536 + 64,901 = 105,437 |
| pair-devin-api | Devin | DeepSeek → DeepSeek | 无 | 通过 | 19,857 + 132,642 = 152,499 |
| pair-api-anthropic | DeepSeek | Sonnet → Sonnet | 无 | 第 1 次未通过（见下），第 2 次通过 | 622,862（含 50 万整笔预留）；140,371 |
| pair-anthropic-plan | Sonnet | Luna → Luna | 无 | 前 2 次未通过（plan_init 400），修复后第 3 次通过 | 125,233；153,301；176,428 |
| pair-api-plan | DeepSeek | Luna → Luna | 无 | 第 1 次未通过（Main 读了未通知的 run 1），第 2 次通过 | 90,807；103,768 |
| pair-anthropic-devin | Sonnet | Devin → Devin | 无 | 通过 | 165,288 + 64,510 = 229,798 |
| select（多候选） | Luna 6 | Sonnet、DeepSeek、Devin → DeepSeek（成本偏好 0，画像应选） | 无 | 第 1 次未通过（选席正确、文件写对，但正式结果为 failed，当时未记录原因），第 2、3 次通过 | 72,098；66,197；65,023 |
| adaptive | Luna 6 | Sonnet → Sonnet | 真实停点两次：run 0 停 → 复估续跑 → run 1 停 → 复估续跑 → run 2 完成 | 第 3 次通过 | 171,765 |
| adaptive（DeepSeek 主，已换下） | DeepSeek | Sonnet → Sonnet | run 0 真实停点；Main 读了未通知的 run 1，又等一个无人答复的 shell 授权直到超时 | 未通过 | 77,774 |
| adaptive（Luna 主，第 2 次） | Luna 6 | Sonnet → Sonnet | run 0 停 → 续跑 → run 1 又停；提示只允许续跑一次，Main 按提示停下 | 未通过 | 118,185 |

六组两两配对全部有一次通过，每个后端都当过主也当过候选；多候选选择、真实 Adaptive 停点与续跑、评审与交付各有通过记录。总账从 1,556,761 到 4,028,307（本矩阵 2,471,546，含一笔被中断请求按整笔 50 万计入），硬上限 1000 万，未重置。

按证据做的返修：Claude 起草的计划包在 Markdown 代码围栏里导致 plan_init 400，现在只拆一层围栏；被中断的流按整笔预留计费、已留下的一笔按整笔计入，不再卡住总账；场景用 plan_init 的约束要求单任务、恢复产品自己的单轮步数上限、无人值守时拒绝授权和提问、允许最多续跑三次（真实 Adaptive 复估把 1 步加倍到 2 步，专家会再停一次）。

**未验清单：** Grok（暂缓）、Factory（跳过）；select 第 1 次失败的原因（诊断字段是之后加的）；成本偏好之外的质量偏好真实选择；Devin 专家的 Adaptive 停点（设计上不适用）；DeepSeek 当 Main 时的 Adaptive 组（两次读错 run_turn，记为不稳定）；Goal 与上下文预算的真实模型测试（未经批准，不做）。画像是写在本次运行目录里的测试画像，没有读用户自己的画像。

### 离线收尾（不发真实请求，2026-12-06 深夜）

只用已有证据：`outputs/test-runs/` 里各组的行记录，以及总账 `sandbox/live-work-order-budget.sqlite` 的逐请求用量（只读）。各组运行目录（工单库、专家存档）已由受管运行器按规则清理，查不到的内容下面写为缺口。

**1. select 第 1 次：选席与绑定正确、文件写对，正式结果却是 failed。** 候选为 Sonnet、DeepSeek、Devin；按测试画像在成本偏好 0 下选中 DeepSeek（L2），只有一个专家绑定，Main 用 `task_get_result(…, 0)` 读到了结果（回执 0）。当时没记录结果里的 remaining。总账里这一组 14 笔请求，比后两次通过时多一笔；按大小看，专家这次发了 5 次请求（后两次各 4 次），而且第二次请求的增量明显更大，符合"中途有一次工具调用失败或被拒，随后又写对"的情形。代码上，正式结果在文件写对时仍判 failed 只有两条路：本轮有被拒的动作（`Refused …`，例如写到冻结路径以外），或有一次编辑回执失败、未确认（`Unconfirmed …`）。这两类都会留在 remaining 里，`review_order` 就返回"有未解决的工具证据"。这是 V1.2 的保守设计：后来的成功写入不会抹掉前面被拒或失败的动作，结果退回 Main 检查，也不授权重试。所以不算产品缺陷，没有改。新增的本地合成回归 `test_a_superseded_refused_write_keeps_the_formal_result_failed_though_the_file_is_right` 重现了同样的现象（文件对、结果 failed、remaining 以 `Refused create_file` 开头）；场景现在会把每次未完成运行的 remaining 记下来。**缺口：** 第 1 次到底是"被拒"还是"编辑失败"，已无法离线确认。是否让同一路径上后来的成功写入消解前面的失败编辑，属于验收口径的选择，需要你决定。

**2. Luna→Sonnet Adaptive（第 3 次）的完整链路。** 冻结与绑定：一个任务，席位 L2 选中 Sonnet，`order_seats` 里只有一行，全程只有一个专家会话（三段运行共用同一个绑定）；`task_push` 只调用一次。三段运行：
- run 0：配置的额度是 1 步（`fusion_steps_min = max = 1`，Adaptive 只放开上限）；专家只发了 1 次请求（总账 16,357）就停在步数额度。停点类型是 step_limit 且没有未解决项，所以取了检查点，结果为 paused，remaining 只有"Finish the acceptance work that is not confirmed in this checkpoint"。
- 继续决策：Main 读到 run 0 的结果后，`task_budget(task_id, 0, last_run_result)` 回执 0（这是复估），再单独调用 `resume(1, task_id)` 回执 0。
- run 1：专家发了 2 次请求（17,394、17,742）后又停住，结果仍是 paused。Main 在通知前读了一次，回执 409（还在运行），等到通知后才正式读取。随后再复估一次、再单独 resume 一次。
- run 2：专家只发了 1 次请求（18,583），给出最终回答，结果 completed；评审通过；交付验证器确认 `notes/status.txt` 里就是代号。
- 额度的来历：按复估公式 `min(band.high, max(band.steps, 2 × 上次已用步数))`，run 1 的额度应为 2、run 2 应为 4。但那次运行没有记录 `task_budget` 的回执数值和每段的已用步数，所以真实链路里的额度是按请求数和公式推出来的，不是记录值。这个场景现在会记下每张回执的额度（`allowances`）、每段的 steps/tokens 和是否取了检查点。本地合成的 Adaptive 组已经断言这条链：一次 push、run 0 用 1 步并取检查点、额度依次为 1 和 2、一次 resume、同一绑定、交付完成。

**DeepSeek 当 Main 时读了没收到通知的 run_turn。** 两份记录：
- adaptive 第 1 次：Main 依次 push → `task_get_result(…, 1)` 回执 404 → 调 shell，之后一直等授权。总账显示专家的 run 0 请求（16,389，停在步数额度）排在 Main 下一次请求（8,022）之前；Main 从 push 那次（7,779）到这次多了 243 token，而它平时每一步只多约 80。按这个增量推断，run 0 的通知（约 150 token）当时已经送到，Main 是读到了通知、却把 run_turn 0 当成 1 去取（像是按 1 起数），并不是没收到通知。
- pair-api-plan 第 1 次：Main 先读 run 1、再读 run 0；那次没有记录回执。
产品端的 404 拒绝和指引都是对的，没有因此重复派工，所以不改产品。新增的合成回归 `test_a_main_asking_for_an_unnotified_run_is_refused_and_nothing_is_dispatched_again` 固定了这个阶段：先 404、提示只读通知里点名的轮次、只派一次工，之后照常交付；判定标准仍保持严格，这一组按原标准算未通过。**缺口：** Main 的原始请求正文没有保存，"通知已送到"只是从 token 增量推出来的，没有直接证据。

**3. 中断请求按整笔 50 万计入（上一轮 c79b618 的改动，本轮没动）。**
- 只影响评测用的测试总账 `sandbox/live-work-order-budget.sqlite`，产品应用本身没有这个账本。
- 行为改在两处：`evals/live_single_model/wire.py` 的 `MeteredWire.stream_lines` 收尾时，没有回报用量的请求现在按整笔预留（50 万）结算；以前是让预留一直挂起，再由 `CampaignBudget._check` 拒绝下一笔请求。另一处是新增的 `evals/live_work_order/budget.py` 的 `charge_unsettled` 和命令行开关 `--charge-unsettled`，把已经挂起的预留按整笔计入。
- 没变的部分：`CampaignBudget._check` 遇到挂起预留就拒绝，这条规则本身没改；第四阶段 Plan 工单用的 `WorkOrderWire`/`_MeteredHttp` 仍是"挂起并阻断"。所以现在两条线的处理方式不一样。
- 实际数字：只有一笔受影响，是 pair-api-anthropic 第 1 次的第 13 笔请求（总账里唯一一笔恰好 50 万的记录）。该组已回报并结算的请求合计 122,862；被中断的那笔没有回报任何用量，保守计提 500,000；该组合计 622,862。这条规则改动之后，再没有出现按整笔计费的请求。
- 账本规则由你决定：一是保留现状（按整笔计入、不阻断）；二是恢复为"挂起并阻断"，那笔记录保持已计入、不退回。

**4. 六组配对与另两组的实际绑定。** 评审方面，所有组都没有绑定独立的评审模型或席位：`order_review` 对每个正式结果做证据核对（`core/fusion/check/review.py` 的 `review_order`），"通过"即结果为 completed。L3 池与 L2 相同，单任务每次都落在 L2。

| 组 | Lead（L1 Main） | 起草计划 | 候选池 | Worker（实际绑定，1 个会话） | 结果 |
| --- | --- | --- | --- | --- | --- |
| pair-plan-devin | Luna 6 / Low | Luna（L1） | Devin SWE 2.1 | Devin `swe-2-1-medium` / Medium | 通过（1 次） |
| pair-devin-api | Devin SWE 2.1 / Medium | DeepSeek（L1 是 Devin，不能起草，由 L2 起草） | DeepSeek Flash | DeepSeek / Low | 通过（1 次） |
| pair-api-anthropic | DeepSeek / Low | DeepSeek | Sonnet 5.5 | Sonnet / Low | 第 2 次通过 |
| pair-anthropic-plan | Sonnet / Low | Sonnet | Luna 6 | Luna / Low | 修复后第 3 次通过 |
| pair-api-plan | DeepSeek / Low | DeepSeek | Luna 6 | Luna / Low | 第 2 次通过 |
| pair-anthropic-devin | Sonnet / Low | Sonnet | Devin SWE 2.1 | Devin / Medium | 通过（1 次） |
| select | Luna 6 / Low | Luna | Sonnet、DeepSeek、Devin | DeepSeek / Low（测试画像、成本偏好 0） | 3 次中 2 次通过 |
| adaptive | Luna 6 / Low | Luna | Sonnet 5.5 | Sonnet / Low（三段共用一个绑定） | 第 3 次通过 |

**产品修复与夹具调整分开列：**
- 产品修复：`core/session/lifecycle.py`（F8，中立生命周期）；空白对话的"目标"按钮（`desktop/frontend`，之后改成纯图标）；`core/harness/planning.py` 能读包在一层代码围栏里的计划（来自 Sonnet 当 Main 时连续 400 的证据）。本轮离线收尾没有改产品代码。
- 夹具与评测调整：`evals/live_fusion_pairs`（单任务约束、恢复产品的单轮步数上限、无人值守时拒绝授权和提问、最多续跑三次、Adaptive 组换成 Luna 当 Main、记录 remaining/额度/步数/检查点等诊断字段）；`evals/live_single_model/wire.py` 与 `evals/live_work_order/budget.py`（上面第 3 点的账本处理）；`tests/fake_fusion_acp.py`（Devin 替身会写入代号）；`tests/test_app_e2e.py`（排队消息测试先等输入框清空）；`tests/test_fusion_pair_matrix.py`（合成矩阵和本轮新增的两条诊断回归）。

**未验清单（不能用 7/7 或 DONE 代替）：** Grok（暂缓）、Factory（跳过）；select 第 1 次的确切原因（被拒还是编辑失败）；真实 Adaptive 每段的额度和已用步数记录值（目前只有推断）；"DeepSeek 读到了通知"缺直接证据；质量偏好下的真实选择；DeepSeek 当 Main 的 Adaptive 组；Devin 专家的 Adaptive 停点（设计上不适用）；独立评审模型（V1.2 的评审只是证据核对）；Goal 与上下文预算的真实模型测试（未经批准）；账本规则的最终取舍（待你决定）。

### 严格账本与三项补测（第 5 轮）

Ryuji 确认按严格口径收尾：只统一评测账本，不改产品计费；没有实测回执，就挂起并阻断后续真实请求。上一轮"被中断的流按整笔预留计入""charge_unsettled"已撤销。

**1. 账本统一（只动评测账本 `sandbox/live-work-order-budget.sqlite`）。**
- 现在三条线规则一致：没有回报用量的请求，预留保持挂起，`CampaignBudget` 拒绝之后的所有请求。第四阶段 Plan 工单线（`WorkOrderWire`/`_MeteredHttp`）一直如此；`evals/live_single_model/wire.py` 的 `MeteredWire`（单模型和 Fusion 配对用）已恢复为这样；Fusion 配对里的 Devin 运行结束后如果没有用量报告，也留下一笔挂起预留。
- 移除了 `--charge-unsettled`。新增 `audit` 表；`reconcile(post, measured, source)` 只能用实测回执结清挂起，并记下回执来源；`--report` 把实测和无回执预留分开列出。不能把预留当作实测、手工解锁，也不能换一条路径绕过。
- 第 105 笔：pair-api-anthropic 第 1 次运行的第 13 笔请求，在该组关闭时被中断，没有任何用量回执。上一轮它被按整笔 50 万计入；现在按两条审计记录（`charged-in-full-without-receipt`、`restored-to-pending`）恢复为挂起。总额 4,028,307 不变，没有冲回也没有重置。分列为：期初（经核实的历史上界）1,000,000，本次活动实测 2,528,307，无回执预留 500,000。
- 第 105 笔是哪个模型发出的没有记录。从该组前几笔的大小（DeepSeek 主约 7–10k，Sonnet 专家约 14–16k）和当时第二个任务的专家已开始运行来看，最可能是经 OpenOX 中转的 Sonnet 请求，这是推断。
- 其余各笔：没有其他挂起或越界记录。Devin 的三笔（第 189 笔 64,901、第 198 笔 64,510、第 204 笔 132,642）来自 Devin 自己的用量报告，在组结束后补记，事前没有逐笔预留，只做了余量预检和看门狗，单列为"实测、事后记账"。
- 同一路径后来写成功，不抹去前一次失败：产品评审维持原样；场景现在逐次列出专家每次工具调用的状态（`expert_calls`），合成回归验证了被拒的写入和随后成功的写入分开列出。

**2. 预算预检。** 已计入 4,028,307，余量 5,971,693。每组的最坏情况是 1,500,000：每笔请求预留 50 万，单组已计入加一笔预留超过 150 万即拒绝。三组合计最坏 4,500,000，小于余量。参考实测：Luna→Sonnet Adaptive 171,765；select 65,023–72,098；DeepSeek 当主的 Adaptive 77,774（那次超时）。上限没有加，现金预算也没有加。

**3. 三项补测：都没有测。** 预检被第 105 笔挂起拦下，三条命令都在登录、目录和任何模型请求之前就返回 blocked（证据：`outputs/test-runs/` 下的 `wittycode-test-l9jipq6u`、`wittycode-test-evi7o646`、`wittycode-test-wbcmgatv`）。证据采集已经准备好，合成运行都通过：
- (a) `adaptive`：记录每张 `task_budget` 回执的额度、每段的步数/Token/是否取检查点、通知序列、每次 resume、绑定数和交付结果。
- (b) `select-quality`：质量偏好 100，按测试画像应选 Sonnet；记录候选、实际选择和理由，单独成组，不拿成本偏好的结果顶替。
- (c) `adaptive-deepseek`：DeepSeek 当主、Sonnet 当专家；记录通知里的 run_turn 和 Main 实际读取的 run_turn，用来区分模型误读和产品缺陷。

**4. 解锁需要什么。** 需要第 105 笔请求的实测用量回执（推断应查 OpenOX 中转上的 Sonnet 用量记录，查不到再看 DeepSeek 的用量记录），然后用 `python -m evals.live_work_order.budget --reconcile 105 --measured <实测值> --source "<回执来源>"` 结清，审计会留痕。不能用预留值顶替。

**5. 分类汇总。**
- 真实通过：第三阶段四个后端（Plan Luna 6、DeepSeek Flash、Sonnet 5.5、Devin SWE 2.1）；第四阶段 explicit、natural（第 3 次，按原标准）；第五阶段三开关全开（单模型池）；Fusion 六组两两配对、select（成本偏好）、Luna→Sonnet Adaptive。
- 合成通过：`tests/test_fusion_pair_matrix.py` 的 10 组（含 select-quality 和 adaptive-deepseek）及 3 条诊断/阻断回归；Goal、换模窗口、生命周期、账本审计等本地回归。
- 未验：三项补测（被阻断）、Grok、Factory、select 第 1 次失败的确切原因、DeepSeek 读到通知的直接证据、独立评审模型、Goal 与上下文的真实测试、Devin 专家的 Adaptive 停点（设计上不适用）。
- 历史失败：pair-api-anthropic 第 1 次、pair-api-plan 第 1 次、pair-anthropic-plan 第 1–2 次、select 第 1 次、DeepSeek 当主的 adaptive 第 1 次、Luna 当主的 adaptive 第 2 次、第四阶段 natural 第 1–2 次。

### 第 105 笔的对账线索与回执门槛（第 6 轮，离线）

本轮没有发出任何请求，没有登录供应商后台，也没有动账本门槛；第 105 笔仍挂起。

**能找到的证据（都不是实测用量）。**
- 时间：那组运行的证据文件写于 2026-12-06 21:13:44.43（UTC+8），受管运行器记录全程 34.89 秒，所以整组的时间是 21:13:09.6–21:13:44.4（UTC+8），即 UTC 13:13:09.6–13:13:44.4。第 105 笔是该组最后一笔请求，在第 104 笔结算之后才开始，并在关闭引擎时被中断。中断发生在证据文件写入前不到半秒，约为 UTC 13:13:44。账本里没有逐笔时间，第 105 笔的开始时间只能落在上述范围内。
- 模型/后端：当时 Main（DeepSeek）这一轮已经因步数上限结束；工单库记录里唯一处于 started 的派发，是第二个任务的 L2 席位，绑定的是 Sonnet 5.5（经 OpenOX 中转、Anthropic Messages 协议）。所以第 105 笔最可能是这位 Sonnet 专家的请求，但这只是推断。另外，旧的计量逻辑只要看到 `message_start` 里的 usage 就会结算；第 105 笔一点用量都没记，说明如果它确实是 Sonnet 请求，被中断前连 `message_start` 都还没收到。
- 供应商请求 ID：没有记录。旧计量既不存响应 ID，`message_start` 也没到。缺少这一项。
- 相邻请求的大小、该组的总量、历史上那 50 万预留，都不能当作这一笔的实测用量。

**去后台定位这一笔需要的最少信息。** 用 WittyCode 里配置的那把 OpenOX API Key，查模型 `claude-sonnet-5-5`、Anthropic Messages 协议、流式请求，时间窗 UTC 2026-12-06 13:13:09–13:13:45，大概率是窗口里最后一笔、在约 13:13:44 被客户端中断的请求。需要拿回：该请求的 ID，以及输入、输出、缓存读写的 Token 数（可能是 0 或部分计费）。OpenOX 查不到时，再在同一时间窗查 DeepSeek（`deepseek-flash`，Chat Completions）。拿到之后，用 `python -m evals.live_work_order.budget --reconcile 105 --measured <实测值> --source "<供应商与请求 ID>"` 结清，审计会留痕。

**回执门槛的核查与收紧。** 原来的 `UsageTally` 会在流里任何位置找名为 `usage` 的字典，并取各字段的最大值。这会把部分用量当成完整回执：Anthropic 流只收到 `message_start` 就断开时，会按"输入 + 1"结算；Chat Completions 的 usage 只有 prompt_tokens 时也会结算；没有 type 的 Responses 事件也会被读到。工单结果里自带的 `usage`（tokens/steps）虽然不会产生用量，但也会被当成"见过 usage"。现在按后端的实际字段，只认终止回执：
- Responses：`response.completed` 或 `response.incomplete`，且有 input_tokens 和 output_tokens；
- Messages：`message_start` 的输入（含缓存）加上 `message_delta` 的输出；
- Chat Completions：带 `choices` 的 chunk（可以为空，也可以同时带最后一个 choice）加上同时含 prompt_tokens 和 completion_tokens 的 usage。

规则细节：各字段明确给出 0 是合法的，可选字段缺失或为 null 按 0 计；缺失、null、空对象、部分 usage、布尔值都不算回执。工单步数这类 `usage` 不会被读入，Adaptive 的步数回执和供应商用量分开记录。总数为 0 的完整回执，账本仍不能结算（门槛未改），预留继续挂起。今后再有请求挂起时，审计表会记下请求开始时间（UTC）、主机与路径、模型和已收到的响应 ID，供人工对账。合成回归在 `tests/test_live_single_model.py`。按旧逻辑，已结算的各笔都来自正常结束的流，没有发现按部分用量结算的记录。第四阶段 Plan 工单线（`plan_meter`）本来就只认 `response.completed`/`incomplete` 里完整的 input 和 output，这次没有改。
