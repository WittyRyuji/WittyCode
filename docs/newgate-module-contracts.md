# 第二阶段：模块入口的最短合同

从仓库根目录用托管运行器执行 `python -B -m scripts.check_module_contracts`。它在 pytest 收集前禁止导入 `desktop.assembly` 和整机夹具 `tests.app_support`，串行执行下列用例。不会启动桌面或连接账号。Session、Provider、Tool、Extension 和 Importer 的冷启动用例另在隔离的 Python 进程限制依赖。用例名称和参数化入口在脚本内；原阶段合成运行共 25 项通过。现行六来源共用契约另见 `tests/provider/test_contracts.py`；这里的独立入口不能替代六来源矩阵或[最终验收](architecture-completion-plan.md)。

| 模块 | 公开入口和合成输入 | 成功的可观察结果 | 失败时必须保留的行为 |
| --- | --- | --- | --- |
| Workspace | `Workspace.register/cwd/reorder/remove`，两个临时目录 | 能选择、排序、移除登记；目录中的文件保留 | 未登记目标不能排序；顺序不变 |
| Prompt | `SubmittedInput.select/remaining`，文本与选定附件 | 保留原文和选定内容，确认后只移除原附件 | 附件缺失报 `InvalidInput`；同编号的新附件不被旧提交消耗 |
| Session | `IndexedSessionStore.read_page`，本地八轮记录 | 首读后五轮，凭游标再读前三轮；无后端启动 | 错项目或记录身份不符不返回正文，不重写损坏记录 |
| Provider | `core/provider/api/transport.py` 的 `ApiTransport.models/stream`，注入 SSE 行流 | 发现不发请求；正常响应发出 `TextDelta` 和 `Finished` | 半截流仍能看到已到的文字，但抛流错误，不发 `Finished` |
| Tool | `ToolRegistry.run`，只复制 `core/tool/`、`core/error/` 与包入口，在临时目录运行 | 创建文件后按正则查到同一文件 | 对受保护文件写入返回错误；原始字节不变 |
| Harness | `core/harness/attempt.py` 的 `start_turn`、`core/harness/runtime.py` 的 `AgentLoop.run`，以事件栅栏控制的模型流 | 调度、对端受理、结束分别可观察 | 未获回应的本地异常结算为失败，不虚报受理 |
| Fusion 协议 | `core/fusion/task/protocol.py` 的 `FusionProtocol.task_get_result`，一次已派发工单 | 正式结算后返回对应 task/run，重复结算不重复发结束事件 | 报告文本不能提前结算；其他任务查询返回未找到，不产生第二次启动 |
| Extension | `ConnectionStore.create_mcp/mcp_commands`，合成声明 | 经过确认后生成扩展命令，不默认信任工具注解 | 未确认不创建连接文件，不启动扩展 |
| Importer | `ImportWorkflow.memories/commit/undo`，临时来源和本地目标 | 预览显示候选且不改来源；确认后得到导入的笔记 ID | 撤销不能删除无关笔记或用户改写过的导入笔记 |
| Memory | `MemoryStore.create/read`，临时笔记根 | 写出的 Markdown 读回内容一致 | 空值、错误范围等返回明确拒绝原因，列表仍为空 |
| 桌面桥 | `CommandBridge.call`，两个具名处理器 | 分页参数只转给读取处理器，结果原样返回 | 非法名称、参数被拒；状态不明的发送只调用一次，不重放 |

边界：这里只证明上述入口在合成输入下独立成立。它不证明某个实际后端能完成连续对话，也不证明分层派工或真实服务可用。
