# 第三阶段：关闭 Fusion 的单模型对话

入口是桌面的 `session.new`（`fusion: false`）和 `session.send`，不是团队会话，也不借用专家来回答。覆盖从生产目录选到的普通会话绑定；模型型号和协议对端均为测试夹具。下表只签合成合同，真实服务均未验证。

| 路径 | 合成证据 | 真实服务 |
| --- | --- | --- |
| 套餐模型、Grok 订阅 | 真实请求编码；套餐走本机 HTTP，Grok 走注入的订阅传输；两者都从模型菜单解析到自有循环 | 未验证 |
| 自定义 API | 从 `core.provider.api.entries.KINDS` 枚举 Responses、Chat Completions、Anthropic Messages、Bedrock Converse，四种对端分别回答自己的线协议 | 未验证 |
| Devin ACP、Factory | 从页面引擎前缀表中枚举原生引擎，启动临时协议子进程；整个场景禁止构造 `AgentLoop` | 未验证；Factory 实服跳过 |

- `test_single_model_loop_contract.py`：六条路径各完成两轮。首轮工具读出项目中的唯一证据；关闭并重开不连接，第二轮请求携带原问题、工具结果和首轮答复。累计用量增长；第三轮在交互工具等待时取消，不再请求。每案恰好三次不同的 `AgentLoop.run`、四次主请求（首轮两步），不提供 `plan_init`。
- `test_single_model_native_contract.py`：两个原生对端分别完成首轮、重开、同一原生会话中的单次审批和第二轮、等待中取消第三轮。转录和用量跨重开，主请求每轮各一次；ACP 的独立命名旁路不算用户回合。
- 故障及权限边界另由 `test_harness_runtime.py`、`test_submitted_turn_isolation.py`、`test_acp_session_contract.py`、`test_factory_contract.py` 和 Provider 流合同覆盖。明确拒绝与投递未确认不走同一恢复路径；不能以调度成功、断流或仅收到 ACK 作为任务完成。
- 已有无 Qt 窗口证据（`test_app_e2e.py`、`test_app_grok_e2e.py`、`test_app_source_entry_e2e.py`）覆盖普通聊天、工具、取消及本机 API 端到端；不是每条协议各有一张窗图。第三阶段未改产品代码或界面，未为这些结论重复跑整机。

以上不验跨后端派工。单模型合同不使用 Fusion 的席位、授权、步数或时间策略。
