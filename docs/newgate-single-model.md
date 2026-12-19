# 第三阶段：关闭 Fusion 的单模型对话

入口是桌面的 `session.new`（`fusion: false`）和 `session.send`，不是团队会话，也不借用专家来回答。覆盖从生产目录选到的普通会话绑定；模型型号和协议对端均为测试夹具。下表先签合成合同；真实服务列是 2026-12-06 的实测，不替代[现行验收](architecture-completion-plan.md)。

| 路径 | 合成证据 | 真实服务 |
| --- | --- | --- |
| 套餐模型、Grok 订阅 | 真实请求编码；套餐走本机 HTTP，Grok 走注入的订阅传输；两者都从模型菜单解析到自有循环 | 套餐 Luna 6 / Low 通过；Grok 未验证（令牌已过期，用户不允许写回续期令牌） |
| 自定义 API | 从 `core.provider.api.models.KINDS` 枚举 Responses、Chat Completions、Anthropic Messages、Bedrock Converse，四种对端分别回答自己的线协议 | DeepSeek Flash / Low、Anthropic Messages 中转的 Sonnet 5.5 / Low 通过 |
| Devin、Factory、Antigravity ACP | 从页面引擎前缀表中枚举原生引擎，启动临时协议子进程；整个场景禁止构造 `AgentLoop` | Devin SWE 2.1 通过；Factory 当时跳过；Antigravity 未列入当时实测 |

- `test_single_model_loop_contract.py`：六条路径各完成两轮。首轮工具读出项目中的唯一证据；关闭并重开不连接，第二轮请求携带原问题、工具结果和首轮答复。累计用量增长；第三轮在交互工具等待时取消，不再请求。每案恰好三次不同的 `AgentLoop.run`、四次主请求（首轮两步），不提供 `plan_init`。
- `test_single_model_native_contract.py`：三个原生对端分别完成首轮、重开、同一原生会话中的单次审批和第二轮、等待中取消第三轮。转录跨重开；Devin 核对模型用量，Factory 与 Antigravity 核对上下文读数，不把窗口读数当作计费用量，主请求每轮各一次；ACP 的独立命名旁路不算用户回合。
- 故障及权限边界另由 `test_harness_runtime.py`、`test_submitted_turn_isolation.py`、`test_acp_session_contract.py`、`test_factory_contract.py` 和 Provider 流合同覆盖。明确拒绝与投递未确认不走同一恢复路径；不能以调度成功、断流或仅收到 ACK 作为任务完成。
- 已有无 Qt 窗口证据（`test_app_e2e.py`、`test_app_grok_e2e.py`、`test_app_source_entry_e2e.py`）覆盖普通聊天、工具、取消及本机 API 端到端；不是每条协议各有一张窗图。第三阶段未改产品代码或界面，未为这些结论重复跑整机。

以上不验跨后端派工。单模型合同不使用 Fusion 的席位、授权、步数或时间策略。

## 真实服务（2026-12-06）

当时的两轮场景：第一轮要求用文件工具读 `evidence.txt` 并只回答随机代号；关闭后从存档重开同一会话，第二轮不用工具复述代号。下表只记录当时的模型与结算，不证明当前版本可登录或完成真实回合。

现行入口是托管运行器内的 `python -m evals.live single --profile <应用数据目录> --backend <后端>`，参数见 `python -m evals.live --help`，两轮判定见 `evals/live/single.py`。历史表里的 Anthropic 中转不是独立的 `--backend anthropic` 选项。真实调用共用 `evals/live/ledger.py` 的累计总账，未结请求阻断后续试验，不新建或重置总账。

| 后端 | 结果 | 结算 Token |
| --- | --- | --- |
| 套餐 Luna 6 / Low | 通过（读文件工具 `Read`，重开后复述正确） | 11,754 |
| API DeepSeek Flash / Low | 通过（改为按资料内模型定位后复跑） | 14,895 |
| API（Anthropic Messages 中转）Sonnet 5.5 / Low | 通过（结算含缓存读写；复跑） | 47,345 |
| Devin SWE 2.1（`swe-2-1-medium`） | 通过 | 36,396 |
| Grok 4.7 / Low | 未验证：访问令牌过期，续期会轮换刷新令牌，用户不允许写回 | 0 |
