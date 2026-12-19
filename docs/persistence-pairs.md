# 持久化读写配对

对应[架构完成计划 §8](architecture-completion-plan.md)。这里列生产接口和核对入口，不是验收状态表。路径以仓库根为起点；工单接口均在 `core/fusion/` 下，除特别注明外，测试在 `tests/` 下。

## 会话与团队

| 数据 | 写入 | 读取与核对 | 回归入口 |
|---|---|---|---|
| 专家、绑定、交接、退役 | `team/registry.py` 的 `FusionRegistry.assign`、`assign_workstream`、`begin`、`finish`、`transfer` 和 `team/agent_team.py` 的 `TeamSettings.prepare_policy`，经 `Expert.to_json` | `FusionRegistry.from_json`；派发、转交和恢复共用 `team.SEAT_ROLES` 与 `Policy.seat_pool`。运行中断按 `interrupted` 恢复，退役不按新模型池重派 | `persistence/test_symmetry.py`、`test_fusion_registry.py`、`test_fusion_parallel.py`、`test_app_fusion_restart_e2e.py`（两次独立启动桌面服务和 Electron，L1 实读检查后退出、重开、续发） |
| 分配与依赖 | `FusionRegistry.freeze`、`routing/router.py` 的 `seal` | `FusionRegistry.from_json` 同样调用 `seal`，再由 `allocation_for` 按工作流和角色查回 | `test_fusion_allocation.py`、`persistence/test_symmetry.py` |
| 任务指标、误路由 | `budget/metrics.py` 的 `Recorder.begin`、`misroute`、`finish` → `FusionRegistry.record_task` → `to_json` | `from_json` → `retained_tasks`、`load`、`summary`。任务误路由计数与旧账本顶层 `misroutes` 分开保存，不能相加 | `test_fusion_metrics.py`、`persistence/test_symmetry.py` |
| 策略、保留团队 | `Policy.to_json`、`team/continuity.py` 的 `snapshot` | `Policy.from_json`、`RetainedTeam.decode`、`restore_usage`。`maxCalls`、`maxTokens` 为旧版回读的零哨兵；席位亲和由 `routing/affinity.py` 编解码 | `test_fusion_continuity.py`、`fusion/test_identity_affinity.py` |
| 全局亲和与会话配置 | `desktop/setting/profile.py` 的 `save_settings` | `load_settings` → `settings_from_dict` → `core.fusion.session_policy`、`TeamSettings.pending` | `fusion/test_identity_affinity.py` |
| 冻结计划、验证用例 | 当前任务图用 `plan/graph.py` 的 `freeze`；旧 `unitPlans` 只保留历史，`plan/verification_case.py` 的 `advance` 更新游标与凭据，`recovery/checkpoint_evidence.py` 的 `reconcile` 核对中断现场 | `plan_view`、`contract_receipts.current_graph`；旧记录由 `FusionRegistry.from_json` 调用 `verification_case.restore`，再核对凭据的专家与修订号 | `persistence/test_order_roundtrip.py`、`persistence/test_symmetry.py`、`fusion/test_interrupt_evidence.py` |
| 专家目录、版本与启停 | `catalog/expert_catalog.py` 的 `ExpertCatalog.create`、`update`、`set_enabled`、`delete` | `snapshot`、`resolve`、`resolve_version`；运行中的任务按冻结版本读取 | `test_fusion_expert_catalog.py`、`fusion/test_identity_affinity.py` |
| 参考数据 | `reference/profiles.py` 的 `ensure`、`refresh`、`refresh_frontiercode` | `load`、`team_snapshot`、`frontiercode_snapshot`；旧分档文件和散列文件只作兼容输入 | `test_fusion_model_profiles.py` |
| 标题尝试 | `core/harness/title.py` 的 `generate` 在请求前后写 `origin.fusionTitleAttempt` | `AgentTeam.restore` 将遗留 `pending` 视为已尝试；`prepare`、`generate` 不重复请求 | `test_fusion_titles.py` |
| 会话、分页 | `core/session/record/store.py` 的 `SessionStore.save`，`IndexedSessionStore.save` 另发分页索引 | `SessionStore.load`、`IndexedSessionStore.read_page`；正文由 `checkpoint/codec.py` 的 `encode_session`、`decode_session` 编解码 | `test_harness_store.py`、`test_history_pages.py`、`persistence/test_symmetry.py` |
| 计划批准与执行 | `core/session/turn/execution.py` 的 `SubmittedTurn.run` 和 `core/session/plan_mode.py` 的 `PlanMode.approve` 经会话检查点发布 | `decode_session`、`SessionLifecycle.open_saved`；批准后仅写入 `starting` 就中断时，恢复为新待确认计划，不自动执行 | `test_plan_approval.py` |
| 归档清单、切换与世代 | `core/session/archive/store.py` 的 `SessionArchive.create`、`enter`、`append_event`、`prepare_dump`、`publish` | `SessionArchive.open`、`current`、`events`、`read_generation`、`locate` 和 `archive/manifest.py` 的 `read_manifest` | `test_session_archive.py`、`test_archive_volumes.py`、`test_archive_publish_recovery.py` |
| Drive 记录与分页 | `drive/store.py` 的 `Drive.put`、`rate`、`set_open`、`set_meta` | `get`、`read`、`read_for_session`、`candidates`、`meta`；按项目或独立会话重开 | `test_fusion_drive_store.py`、`persistence/test_symmetry.py` |

## 工单库

`task/job_store.py` 的 `JobStore` 在打开时调用 `task/job_schema.py` 的 `migrate`。结构和回滚见 `persistence/test_job_store_schema.py`；业务写入、独立进程读回与重放见 `persistence/test_order_roundtrip.py`、`persistence/test_result_metadata.py`、`test_fusion_v12_contract.py`。下表中 `settle`、`task_get_result`、`latest_result`、`order_card` 均在 `task/task_get_result.py`。

| 版本与表 | 写入 | 读取 |
|---|---|---|
| 1 `plans` | `plan/plan_init.py:plan_init`、`task/task_push.py:commit_start`、`recovery/resume.py` 的计划接管 | `job_store.plan_of`、`plan_init.plan_view` |
| 1 `members` | `plan/plan_join.py:plan_join`，由入队和接管调用 | `plan_view`、`task/authorize.py:verify` |
| 1 `tasks` | `plan_init`、`task_join.enqueue`、`task_budget.estimate_for`、`commit_start`、`settle` | `job_store.task_of`、`task_view`、`execution_view`、`task_budget.existing_estimate` |
| 1 `order_seats`、`order_choices` | `plan_init` 固定 `RuntimeWorkPolicy.place` 结果 | `execution_view` 读取席位、模型、推理档和理由；旧任务没有理由仍保留席位 |
| 1 `check_seats` | `check/checks.py:Checks.insert` | `execution_view`，可为 L1、L2、L3 |
| 1 `dispatch` | `enqueue`、`task_push`、`Delivery.begin`、`commit_start`、`void_claim`、`settle`、计划接管 | `job_store.dispatch_of`、`recovery/resume.py` 核对在途派发 |
| 1 `delivery_bindings` | `Delivery.begin` | `task_push.pending_binding`、`commit_start`、计划接管 |
| 1 `delivery_writes` | `Delivery.begin` 的写入租约、`settle` 的实际越界记录 | 后续 `Delivery.begin` 读取在途租约；`task_get_result` 还原越界路径 |
| 1 `results` | `record_result` 和接管经 `settle` 写入 | `task_get_result`、`latest_result`，扩展事实不写进旧文档 |
| 1 `contract_receipts` | `task/contract_receipts.py:attest` | `review_subject`、`verify_inputs` 按图版本读回，不将事后观察算成交付 |
| 2 `delivery_baseline` | `Delivery.begin` | `job_store.delivery_baseline` 供回执、恢复、收尾、无进展检查共用。没有行与有行但指纹为空不同 |
| 2 `usage_ledger` | `settle` 分列记录 `round`、`wrapup` 和审批秒数 | `task_get_result`、`order_card`、`task_budget`；收尾不占正轮用量 |
| 3 `user_limits` | `plan_init` 核对原文，计划接管复制来源 | `plan_view`、`task_of`、`task_budget` |
| 3 `handoffs` | `settle` 存专家确认或主机回退 | `task_get_result`、`order_card`、`task_budget.no_progress` |
| 3 `observations` | `settle` 按派发代和调用写入 | `task_get_result`、`latest_result` 固定恢复为 `provesCompletion=false` |
| 3 `watch_reports` | `settle` 按 `repeat` 或 `stuck` 记录指针 | `task_get_result` 按当轮暂停原因找回对应报告 |
| 4 `task_identity` | `job_store.bind_identity` 由 `plan_init` 与 `Checks.insert` 调用 | `task_of`、`plan_view`、`task_view`，旧数据按工单类型取身份和版本 0 |
| 5 `shell_changes` | `task/order_evidence.py` 的 `observe_shell` 将命令期间观察到的变化记入 `origin.fusionOrder.shellChanges`；`settle` 与正式结果在同一事务按工单和轮次写入 | `task_get_result`、`latest_result` 还原 `unattributed_out_of_scope` 和 `incomplete`。目录通知不能确认写入者，不并入 `out_of_scope`，也不作为交付回执 |

`architecture/test_guides.py` 逐版打开同一工单库，按每张表首次出现的版本核对上表。并发写入与专家命令的区分见 `fusion/test_permission_passthrough.py`。
