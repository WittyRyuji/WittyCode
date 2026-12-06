# 第一阶段：架构与 Electron 源码验收

以独立设计图的 F1.01–F1.14 为准。本表区分生产调用、已观察的行为和剩余差距；不把行数、测试总数或假对端当成真实服务验收。

| 项 | 实际入口 → 所有者 | 核对点（测试文件在 `tests/`） |
| --- | --- | --- |
| F1.01 装配 | `desktop/assembly.py` → 具名 `CommandBridge`、`PageBootstrap`、`ServiceLifetime` | `test_desktop_command_bridge.py`、`test_desktop_lifetime.py`：接入页面不提交提示，退出后迟到的首屏不返回成功；多个退出调用只关闭一次引擎。 |
| F1.02 项目/侧栏 | `desktop/ui/project_panel.py` → `workspace/project.py`；`desktop/sidebar.py` 消费显示行 | `test_workspace_project.py`、`test_app_project_order.py`：移除登记不删项目；侧栏排序不改变会话身份。 |
| F1.03 会话 | `SessionLifetime`、`OwnedSessions`、`Replacement` → 归档、重开与候选提交 | `test_session_lifetime.py`、`test_session_replacement.py`：历史和用量在绑定提交时一起接管，不需要页面回调补写。 |
| F1.04 回合 | Composer → Prompt → `SessionOutbox` / `TurnDispatch` → Harness | `test_submitted_turn_isolation.py`、`test_session_delivery.py`：旧流、旧速度查询、旧目标回调不能更新新绑定；静默 EOF 不重发。 |
| F1.05 页面 | `desktop/frontend/page` 持有状态合同、首屏事件交付、归约、分页与导航；`store.ts` 只组装选中的动作集 | `page-startup.test.mjs`：快照前缓存会话增量，断线、拒收后丢弃迟到的快照及增量，窗口仍可关闭。`test_shell.py`：生产窗口缺 preload 只报错；显式预览无桥也能用演示数据发送。`test_app_turn_window_e2e.py` 实测首开 96–100、空闲无正文读、向上再读 91–95。 |
| F1.06 账号/模型 | `core/provider` 管认证和发现；`openai/{directory,plan_transport}.py` 不创建会话 | `test_chatgpt_engine.py`、`test_app_speed_options.py`、`test_fusion_backend_contract.py`：过期目录不授权速度档；非套餐模型按实际后端查能力。 |
| F1.07 换绑 | `core/harness/{backend_change,switcher}.py` → `core/session/replacement.py` | `test_backend_switcher.py`、`test_session_replacement.py`：候选失败或失去原绑定时不发布，不改原账本。 |
| F1.08 团队 | `core/fusion/protocol.py` → 六个操作；`SessionDriver` 绑定已有执行器 | `test_fusion_protocol.py`、`test_fusion_session_driver.py`：查询不启动。`plan_join` 在内部使用；`recovery.py` 中旧委派的字面量用来识别存档回执，不是工具注册。此处不验算法。 |
| F1.09 文件 | `desktop/ui/file_panel.py` 用户预览；`core/prompt` 附件；`core/tool` 工作区读写 | `test_app_files.py`、`test_attachments.py` 和 Electron 预览用例分开验证。 |
| F1.10 设置 | `desktop/setting/preferences.py` 写配置，`engine_values.py` 在装配时为三种引擎提供各自的只读值 | `test_profile_data_layout.py`：生产引擎能看到后续设置变更，不能写回字段、修改团队席位列表或访问其他后端的路径和界面偏好；`test_desktop_preferences.py` 验证持久化。 |
| F1.11 扩展 | `core/extension` 的发现、清单、主机和 Hook；桌面面板编辑配置 | `test_connections.py`、`test_app_connections_e2e.py`；扩展声明不代替工具授权。 |
| F1.12 导入 | `core/importer` 协调候选；`core/{session,memory}/import_target.py` 持有各自写端 | `test_import_destinations.py`、`test_app_import.py` 区分预览、确认和撤销。 |
| F1.13 记忆 | `SessionCuration` 消费已结算会话，`TurnCapture` 每个逻辑会话只观察一次；桌面负责复核展示 | `test_app_memory_curate.py`、`test_app_api.py`：没有合适的旁路不借另一种后端；Fusion 回合不另开无预算请求。 |
| F1.14 宿主 | `desktop/ui` 的 Electron 主进程、preload、私有 stdio 与音频；关闭页不回退到旧宿主 | `scripts/check_no_qt.py` 在独立解释器确认四种 Qt 绑定和 qasync 均不存在，再串行跑真窗用例，包括发送、流式、取消、历史、设置、预览、退出。 |

## 原 15 个长文件的核对基准

基准是 `da03127` 中 `test_code_conventions.py` 的 `PENDING_SPLIT`，不是从当前最大的文件倒推。现在实现文件检查统一上限，没有这 15 项的豁免。以下列出分开的职责，而非只列新路径：

- `app_core`、`fusion/runtime`、`session/conversation`、`session/turn_flow`：桌面装配和显示 / 工单驱动、授权与结果 / 会话状态与记录 / 单次投递、结算与中断。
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
| FusionRuntime 按 F7 拆分 | `core/fusion/runtime.py` 已删除。F7.01 `gates.py`（`TeamGates`）、F7.02 `metrics.py`、F7.03 `expert.py`（`ExpertDirectory`）、F7.05/13 `router.py`、F7.06 `review.py`、F7.07 `drive/drive_io.py`、F7.08 `map.py`、F7.09 `task_assemble.py`、F7.10 `core/harness/rating.py`（`RecordRatings`）、F7.11 `task_budget.py`（`TeamBudget`）、F7.12 `agent_team.py`（`TeamSettings`）与 `agent_model_selection.py`、F7.13 实例绑定 `core/harness/binding.py`、F7.14 检查点 `core/harness/checkpoint.py`、F7.16 `assembly.py`（`FusionTeam`）。没有生产调用的主代理恢复日志、`_commit_evidence`、`_actual_model` 连同只为它们存在的测试删除（G5）。 |
| 授权归 Harness（F5.07、F6.04） | `core/tool/permissions.py` 移为 `core/harness/permissions.py`；工具审批等待 `ToolApprovals` 也在此，模型提问 `TurnQuestions` 在 `core/session/service.py`。 |
| 首次投递与发前检查点（F5.09/12） | `core/session/turn_dispatch.py` 移为 `core/harness/checkpoint.py`，另含状态事务用的 `StateCheckpoint`。 |
| 用量累计（F5.10、F6.05、F8.04） | `core/session/token_count.py`（原 `tokens`、`usage`、`turn_meter`）。 |
| Prompt 输入/输出（F8.10） | `core/prompt/input.py`（用户消息及其存档形态）、`core/prompt/output.py`（助手条目、共用工具名、命令结果）。 |
| 导入转换 | `core/importer/convert.py`（原 `split.py` 加上 `Builder` 与工具行）。 |
| ACP 连接与整轮（F8.06、F8.08） | `core/provider/acp/rpc.py`（原 `routing.py`、`warm.py`）、`core/provider/acp/turn.py`（原 `prompt_delivery.py`）。 |
| 目录 | React 页面工程在 `desktop/frontend/`；`desktop/asset/`；工程样例在 `dev-tool/`；受管测试运行器在 `core/test_runs.py`，`desktop/` 下不再有 `core/`。 |

**尚未完全对齐（如实记录）：**

- F8.02 停放与唤醒已归 `core/provider/acp/engine.py`（`WarmConnection`），与 HTML 一致；F8.08 一轮原生回合的发送、跟进、失败、完成与收尾归 `core/provider/acp/turn.py`（`NativeTurns`）；关闭时取消在途回合并关闭原生会话的连接动作归 `core/provider/acp/rpc.py`（`release_native`）。
- F8.06 关闭、放弃、断线与重连的状态迁移抽成中立的 `core/session/lifecycle.py`（`HandleLifecycle`，不导入自有循环、Provider、Fusion 或桌面），`core/session/service.py` 的 `SessionLifecycle` 与 ACP 的 `DevinController` 都用它；各引擎要释放的进程、原生会话和存档锁仍作为步骤留在各自一侧。`tests/test_acp_headless.py` 的隔离合同保持不变并通过。
- F5.01 自有会话的新建、重开、就绪、放弃、关闭与重连归 `core/session/service.py`（`SessionLifecycle`）；`HarnessSession` 保留记录、状态与监听者，设置与 Fusion 切换仍委托给已有所有者。
- `desktop/sandbox/` 的最终位置 HTML 写明另行评审，未动。原在 `desktop/` 根下的导入、记忆面板与错误文案已归 `desktop/ui/`，官方技能与受管测试提示归 `desktop/setting/`。
- 页面工程的构建、mock 与检查脚本随页面留在 `desktop/frontend/`；HTML 注明不承诺把工具链都搬进同一目录。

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
