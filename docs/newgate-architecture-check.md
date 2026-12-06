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
