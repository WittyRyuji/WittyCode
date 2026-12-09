# WittyHarness 引擎身份与 Fusion 错误归属：改动评估

基线：`dev · 5a5c5dc`，2026-12-10。本文是静态影响评估，不是实施记录。没有访问用户存档、查凭证、运行产品测试或调用真实模型。

## 1. 结论与规模

**完整治理是一次中大型、跨层修改；恢复故障的诊断不需要等它做完。** 建议先修三个有直接用户影响的问题：恢复报错没有具体原因、非 Plan 会话可能显示 Plan 套餐徽标、供应商推理超时可能显示成 ChatGPT 登录超时。这一批不改引擎标识、不迁移存档。

| 交付包（按首次涉及的文件去重） | 生产文件 | 测试文件 | 在线评测工具 | 本包小计 | 累计 |
|---|---:|---:|---:|---:|---:|
| A. 恢复诊断、套餐徽标、错误提示纠正 | 7 | 5 | 0 | 12 | 12 |
| B. 会话、Fusion 和推理错误分层，保护派工及重试 | 24 | 8 | 0 | 32 | 44 |
| C. 自有引擎采用中立标识；兼容旧身份、历史、UI 和文案 | 24 | 7 | 0 | 31 | 75 |
| V. 五模型真实矩阵、重开续发与用量证据 | 0 | 2 | 4 | 6 | 81 |
| **合计** | **55** | **22** | **4** | **81** | — |

**怎么理解 81：** 这是附录中 **81 个已存在且互不重复的候选路径**，是估算基准，不是断言最终 Git 差异必有 81 个文件。测试项有的只需复跑；新错误类型若拆到新文件、类型检查发现未列出的消费者，实际差异也可能增加。本文档和生成的包、截图、回执均不计数。同一文件跨包使用只计第一次，例如 B 仍须验证 A 中的错误展示，C 仍须验证 B 中的归档写入。

**决策口径：** 只要改善当前故障诊断，取 A 中的恢复子项即可；要修用户看得见的问题，做 A（12 个候选）；要完整改成 WittyHarness 并保留旧会话，做 A+B+C（75 个）；要按已约定的真实模型标准交付，则另计 V（合计 81 个）。**A 或改名本身都不能证明已修好报告中的旧会话。**

## 2. 实测盘点：命中不等于应改

以下是对固定 Git 提交中受版本控制文件的扫描，不含用户目录、运行历史或依赖。对每个文件只计一次。A 列是标识符 `ChatGPTError`；B 列是精确引号字符串 `chatgpt` 或标识符 `OWN_ENGINE`；C 列是精确引号字符串 `cg:` 或 `wittyharness`。列会重叠；最右列是集合并集。

| 扫描分组 | 纳入文件数 | A：错误类型 | B：引擎候选 | C：兼容标记 | 去重命中 |
|---|---:|---:|---:|---:|---:|
| 生产代码（见下方脚本定义） | 540 | 34 | 37 | 3 | **67** |
| 测试及检查脚本 | 470 | 36 | 63 | 20 | **109** |
| `evals/live` 评测工具 | 11 | 0 | 1 | 0 | **1** |
| 前端 mock / Review 演示 | 8 | 0 | 4 | 0 | **4** |

**67 个生产命中分布：** `core/session` 14、`core/fusion` 6、`core/provider` 13、`core/memory` 2、`core/prompt` 1、`core/extension` 1、`desktop/setting` 9、`desktop/ui` 10、`desktop/frontend` 10、`desktop/assembly.py` 1。109 不是需要改写的测试数量，也不是既有用例已覆盖的问题数量。

**为什么实施候选不是命中清单的子集：** 登录/OAuth 的 `ChatGPTError` 是真供应商语义，应当保留；相反，`core/fusion/detail_seat.py` 捕获的是 `RequestNotSent`，`desktop/frontend/src/lib/vocab.ts` 用的是不带引号的对象键，`core/importer/workflow.py` 写的是面向用户的文案。三者都不会被上述正则完整捕获，却分别关系到用量、权限和错误归属。第二轮按调用方、身份读写和用户可见结果补了候选，不能用一次字符串替换实施本改造。

<details><summary>复核命中数：在项目根目录用 Python 运行（只调用只读 Git 命令）</summary>

```python
import subprocess

rev = '5a5c5dc'
roots = ['core', 'desktop', 'tests', 'evals/live']

def git(*args):
    return subprocess.check_output(['git', *args]).decode('utf-8').splitlines()

def group(p):
    if set(p.split('/')) & {'node_modules', 'build', 'dist', '__pycache__'}:
        return ''
    if not p.endswith(('.py', '.ts', '.tsx', '.js', '.mjs')):
        return ''
    if p.startswith(('tests/', 'desktop/frontend/check/', 'desktop/ui/tests/')):
        return 'T'
    if p.startswith('evals/live/'):
        return 'L'
    if p.startswith(('desktop/frontend/src/mock/', 'desktop/frontend/src/components/Review.')):
        return 'D'
    if p.startswith(('core/', 'desktop/setting/', 'desktop/ui/', 'desktop/localization/',
                     'desktop/frontend/src/')) or p in (
        'desktop/assembly.py', 'desktop/sidebar.py', 'desktop/frontend/bridge.ts',
        'desktop/frontend/types.ts', 'desktop/frontend/protocol.ts',
    ):
        return 'P'
    return ''

files = {p: group(p) for p in git('ls-tree', '-r', '--name-only', rev, '--', *roots) if group(p)}
patterns = [r'\bChatGPTError\b', r'''["']chatgpt["']|\bOWN_ENGINE\b''',
            r'''["'](cg:|wittyharness)["']''']
sets = [{s.split(':', 1)[1] for s in git('grep', '-I', '-l', '-E', pat, rev, '--', *roots)}
        for pat in patterns]
for g in 'PTLD':
    scope = {p for p in files if files[p] == g}
    print(g, len(scope), *(len(scope & hit) for hit in [*sets, set.union(*sets)]))
```

这是定位相关边界的定向扫描，不是全仓字符串总数。不包括历史文档、发布物、第三方依赖、工具尖峰、其他评测套件或用户数据。

</details>

## 3. 行为证据、风险与边界

| 现象和触发条件 | 基线证据（仓库相对路径与行号） | 用户影响 / 处理 |
|---|---|---|
| 恢复团队时，多种 `FusionError` 被统一转换成 `ChatGPTError(code="fusion")`；原异常是 Python cause，但正常桌面命令只回传格式化文本 | `core/session/service.py:293–301`；`core/fusion/recovery.py:165–182`；`desktop/ui/service.py:158–164` | **高，诊断缺失。** 区分存档结构、账本、模式和固定主模型不符。只记录脱敏原因码及检查阶段，不转储 `saved.fusion`，不放宽拒绝条件。 |
| 前端用“引擎为 chatgpt 且来源不以 api: 开头”代替“套餐来源确为 GPT Plan” | `desktop/frontend/src/components/Composer.tsx:134–143、345–347、524`；`desktop/setting/model_menu.py:289–297` | **用户可见。** 在受控原生模型担任 Fusion 主模型或来源未知时可显示 Plan 用量链接。只在已确认的 Plan 来源显示；这不是实际误扣费的证据。 |
| 推理流把供应商 `error.type` 放入 `ChatGPTError.code`；无 HTTP 状态可原样返回。公共提示按 `timeout` 等码匹配登录文案 | `core/provider/api/anthropic_messages.py:319–325、349–350`；`core/provider/api/backend.py:107–129`；`core/provider/openai/errors.py:152–154、175–188` | **用户可见。** 流内推理 `timeout` 可能被提示重新登录 ChatGPT。以错误领域和来源判定；真正 OAuth 超时继续给登录指引。HTTP 401/429、流内错误不能混为一类。 |
| Devin ACP 的本地拒绝和中断、Factory 未回报告都借用 OpenAI 类型；工单收尾按该类型决定是否标“运行不完整” | `core/fusion/acp.py:601–613、900–906`；`core/fusion/factory_seat.py:115–120`；`core/session/turn_execution.py:424–444` | **高，涉及恢复和外部副作用。** 错改类型会丢重试资格，或把可能已送达的请求当未发送。按派发阶段分类、保持冻结绑定，不自动重放。 |
| 存档占用、检查点写入失败和归档不可用都是本地错误。派工前保存失败时，路由器只在捕获特定类型后撤回标记 | `core/session/checkpoint_writer.py:81、183–215`；`core/session/archive_mirror.py:89–99`；`core/fusion/router.py:480–499`；`core/session/turn_flow.py:68–76` | **高。** 抛出端和回滚端须同批迁移；不得在保存失败时继续派工，不得将本地失败计作供应商拒绝。 |
| `engine="chatgpt"` 不只是标签，还用于引擎查找、行键、历史读取、归档接回、记忆使用限制和前端权限选择 | `desktop/assembly.py:193–196、353`；`core/session/identity.py:13–18`；`core/session/archive_binding.py:186–202`；`desktop/ui/history_pages.py:85–87、107–108`；`core/memory/turn_capture.py:63–85`；`desktop/frontend/src/lib/vocab.ts:35–58` | **最高迁移风险。** 只换常量会导致查不到旧行、跳过接回归档、误用另一模型的侧请求或权限选项。兼容入口先于新标识写出。 |
| 附件、导入及通用日志仍把自有引擎写成 ChatGPT；模型提问者仅分 API 与 ChatGPT Plan | `core/session/conversation.py:643–659`；`core/importer/workflow.py:265–274、309–316`；`core/session/turn_execution.py:440–455` | **中低。** 只有已知来源才标供应商。文件不可读归附件处理，存档写失败归本地存储；日志分别标引擎和实际后端。 |

**没有证实的事：** 原会话究竟在哪个校验失败、其存档字段实际值、近期提交是否造成该会话的格式变化。左侧模型的合法 `@priority` / `@ultrafast` 会被 `native_model()` 还原，不能单凭后缀判定不匹配。另一次 `get_detail` 的 `JSONDecodeError` 是取证协议问题，不是本报告证明的恢复根因；不得用吞错或伪造取证成功来跑通验收。

## 4. 建议设计：把四个问题分别回答

| 问题 | 由什么回答 | 保留什么 |
|---|---|---|
| 谁管理会话？ | 自有引擎规范标识建议为 `wittyharness`，显示名 `WittyHarness`；独立原生引擎仍是 Devin / Factory | 输入和历史允许旧引擎值 `chatgpt`。别名只在**引擎字段**生效，不作为模型或供应商别名。 |
| 是什么工作模式？ | 普通会话或 Fusion 团队；侧栏 Fusion 来源保持 `WittyFusion` | Fusion 不是新的计费来源；实体仍是一条逻辑会话。 |
| 谁执行 / 计费？ | 解析本轮绑定的模型、来源和连接；只有 GPT Plan 来源能展示 Plan 用量 | 保留 `chatgpt:<model>`、速度档、OAuth、`chatgpt.*` 账号命令、真实登录/额度文案；不重命名账号目录、不搬数据。 |
| 哪里失败、请求发了没有？ | 本地会话/存储错误、自有 Fusion 恢复/派工错误、供应商推理错误、供应商登录错误分别表达；派发状态独立记录 | 可用 `WittyFusionError` / `WittyFusionRestoreError` 表达 Fusion 领域，复用已有 `core/provider/errors.py` 的中立 `InferenceError`。不要让所有领域错误继承 `ChatGPTError`，也不要把所有本地故障塞进 Fusion。 |

诊断契约建议只含 `domain`、稳定的 `reason_code`、恢复/派发阶段、可选的后端类别、是否确认未发送。保持现有“未知用量即阻断”和待定请求语义；不把供应商正文、密钥、存档片段、原始对话或完整异常对象直接写日志。界面显示操作建议，而非原始堆栈。命名不是解决方案本身：错误展示、重试、工单回滚和计量的消费者须一起核对。

## 5. 实施、兼容和撤回顺序

1. **A 可单独交付。** 在隔离项目生成合法存档，加上结构损坏、非法 `enabled`、模式冲突和真正主模型不匹配的负例；让错误走桌面真实命令路径。比较拒绝前后存档字节，确认不发请求。同步修已确认来源才显示徽标、推理超时不进入登录文案。A 不改任何存储键；若无法复现实际旧档故障，交付表述为“诊断已改善”，不是“原会话已修复”。
2. **B 按生产者与消费者一起切换。** 先让展示与收尾同时识别新旧类型，再切换抛出端；分开本地拒绝、发出后中断、可证实供应商拒绝及未知用量。特别核对派工前回滚、暂停/精确恢复、停止 Main 后的专家、讨论与取证预算。`core/fusion/detail_seat.py:170–176` 仅在确认未发送时退回调用计数。这项语义不得随改名改变。共享 HTTP/流解析不是自动改名对象，必要时在适配器边界转换；保留不可信正文和凭证的脱敏保护。
3. **C 先兼容读，再规范运行时身份。** 集中把旧 `engine` 映射成新值，但引擎注册和监听只注册一次，避免双监听、重复事件或关闭两次。保留已发布的 `cg:` 行键和原生会话键；用同一行和逻辑归档接回，不生成第二条历史。`archive_segment()` 现有的 `fusion` / `gpt` / `wittyharness` 和连接身份有自己的含义，**不等同于 `Session.engine`**；无需重写既有 manifest。模型前缀、账号设置、API 密钥、存档目录均不做全局替换。逐个检查 Python → 桌面桥 → TS 联合类型 → 缓存 / 侧栏 → 重开路径，来源未知时不推测计费账户。
4. **撤回边界。** 首版优先“运行时规范化 + 对旧版兼容的落盘/行键”；只有双方读写或已验证的兼容序列化成立时才写新格式。隔离环境验证“旧版写 → 新版读、续发 → 本轮兼容版本再读”。未验证旧版读取前，不承诺降级兼容、不强行写新值。出错时可停止新版写出并撤回代码，不改原档、不清缓存碰运气、不放宽权限。
5. **V 与前三包相互独立核算。** 准备评测可以提前；最终在线验收必须针对最终候选提交。当前 `evals/live/fusion.py:56–72` 只有四个后端轮换，`run_group` 的入口是单次打开并发送。不能把旧报告、替身工单或一个进程内连续两次发送当作新版重开验收。

**排期估算（非承诺）：** 按一位熟悉项目的工程师、现有工具可用、不动用户数据估算：A 约 1–2 工程日；B 约 2–4；C 约 2–4；V 的改造与证据核对约 1–2。合计约 **6–12 工程日**，不含排队、认证故障、用量挂起等待或尚未定位的原会话修复。最大的变量是旧身份兼容、断流后的不可重放语义，以及真实后端是否稳定完成新版取证，而非改文案所花的时间。

## 6. 测试、在线矩阵和交付判据

| 关卡 | 具体检查 | 判定 |
|---|---|---|
| 错误归属 | 同一 `timeout` 分别来自 Plan OAuth、API 流、原生执行层；另测 401/429、缺回执和本地写盘失败 | 对应领域和建议正确；只有真的登录失败才提示登录。保留原错误因果及脱敏原因码，不返回原始凭据或正文。 |
| 派工与用量 | 保存前失败、确认未发送、已接收后断流、失败/取消、账本未结 | 分别验证是否发出、是否退回预留、工单标记是否撤回；不得换模型重放，不记虚假的成功。Factory 保留离线合同测试，不列入在线矩阵。 |
| 存档与身份 | 旧普通 / Fusion、合法速度档、真实不匹配、禁用/保留团队、缺字段、跨后端交接、关闭进程重开 | 旧键仍能找到历史；重复重开不增加会话或事件；仅同一身份可接回；错误拒绝不改存档，合法旧格式可续发。 |
| 界面与约束 | 模型目录尚未就绪，Plan、API、Grok、受控原生主模型；侧栏、权限、记忆、附件、导入 | 非 Plan 或来源未知不显示 Plan 徽标/用量链接；Fusion 来源不闪回供应商；保留 API 不借 Plan 记忆侧请求、原生只读边界。用隔离 Electron 窗口实看。 |
| 集成与交付 | 先定向，再 Python 全量、前端类型/单测、静态检查、桌面构建；用最终产物重开 | 只用本项目托管/自管入口；隔离目录和桌面；新快照不覆盖旧包。逐项区分自动回归、真窗、在线调用和未验证。 |

**已约定的在线矩阵（均为目标席位，验收以实际绑定为准）：**

| 组 | L1 / Main | L2 | L3 |
|---|---|---|---|
| A | GPT Plan · Terra 6.1 | API · DeepSeek Flash | Grok 订阅 · Grok 4.7 |
| B | API · DeepSeek Flash | Grok 订阅 · Grok 4.7 | GPT Plan · Astra 6.2 |
| C | Grok 订阅 · Grok 4.7 | GPT Plan · Astra 6.2 | Devin · SWE 2.1 |
| D | GPT Plan · Astra 6.2 | Devin · SWE 2.1 | GPT Plan · Terra 6.1 |
| E | Devin · SWE 2.1 | GPT Plan · Terra 6.1 | API · DeepSeek Flash |

每一层五个模型各实任一次。保留完整候选池，实际选席由生产逻辑执行；预期和实际不符不能记通过。模型目录须能确认 Astra 6.2，不用旧 Astra 型号代替。每组跑“首轮取证 → 实施工单产出唯一标记 → 完全关闭并用新进程重开 → 同一会话发送第二条消息并核对标记”；记录构建号、实际模型/席位、可核对回执、产物及用量。独立证明第二条只发送一次、旧工单未重派。取证只使用权限可强制的席位，不为矩阵覆盖放开原生工具。

先跑 A，遇到共性失败先止损。沿用既有 **1 亿 Token 累计总账、不清零、只用余额、有未结请求即停**。运行前确认所有后端的用量能纳入硬上限，特别是原生报告；不能安全预留或核验则记阻塞。无替身补位、不另建账本绕过挂起。**本评估在线运行 0 次。** 五组通过和原会话根因复现分别报告；前者不能替代后者。

## 附录：81 个候选文件（仅指当前基线已有路径）

下面是按责任指定的工作清单，不是把搜索出的文件全部改一遍。`P` 是生产变更/联调点，`T` 是优先补测或复跑的测试，`L` 是在线评测工具。后续拆出新模块时，以最终实际差异更新估算。

### A：7 P + 5 T

```text
P core/session/service.py
P core/fusion/policy.py
P core/fusion/recovery.py
P core/fusion/registry.py
P core/provider/openai/errors.py
P desktop/ui/errors.py
P desktop/frontend/src/components/Composer.tsx
T tests/test_chatgpt_errors.py
T tests/test_fusion_recovery.py
T tests/test_provider_stream_boundary.py
T tests/test_app_fusion_menu_e2e.py
T tests/test_app_fusion_recovery_e2e.py
```

### B：24 P + 8 T

```text
P core/provider/errors.py
P core/provider/openai/http.py
P core/provider/api/backend.py
P core/provider/api/anthropic_messages.py
P core/provider/api/bedrock_converse.py
P core/provider/api/chat_completions.py
P core/provider/grok.py
P core/session/checkpoint_writer.py
P core/session/archive_mirror.py
P core/session/turn_flow.py
P core/session/turn_execution.py
P core/session/summary_commands.py
P core/session/summary_source.py
P core/session/model_engine.py
P core/session/observe.py
P core/fusion/acp.py
P core/fusion/factory_seat.py
P core/fusion/native_seat.py
P core/fusion/router.py
P core/fusion/summary.py
P core/fusion/title.py
P core/fusion/debate_bridge.py
P core/fusion/detail_seat.py
P desktop/setting/model_handoff.py
T tests/test_checkpoint_destinations.py
T tests/test_checkpoint_worker.py
T tests/test_fusion_acp_recovery.py
T tests/test_fusion_backend_contract.py
T tests/test_fusion_timeout.py
T tests/test_fusion_detail_seat.py
T tests/test_fusion_title.py
T tests/test_providers.py
```

### C：24 P + 7 T

```text
P core/session/identity.py
P core/session/archive_binding.py
P core/session/engines.py
P core/session/conversation.py
P core/session/live.py
P core/session/events.py
P core/memory/turn_capture.py
P desktop/assembly.py
P desktop/setting/backends.py
P desktop/setting/catalog.py
P desktop/setting/binding_models.py
P desktop/setting/model_menu.py
P desktop/setting/session_choices.py
P desktop/ui/history_pages.py
P desktop/ui/sidebar_listings.py
P desktop/ui/display_cache.py
P desktop/ui/session_presentation.py
P desktop/ui/memory_wiring.py
P desktop/frontend/types.ts
P desktop/frontend/src/lib/models.ts
P desktop/frontend/src/lib/params.ts
P desktop/frontend/src/lib/vocab.ts
P desktop/frontend/src/components/blocks/Prompts.tsx
P core/importer/workflow.py
T tests/test_archive_handoff.py
T tests/test_archive_runtime.py
T tests/test_app_memory_curate.py
T tests/test_app_speed_options.py
T tests/test_fusion_switch.py
T tests/test_attachments.py
T desktop/frontend/check/sidebar.test.mjs
```

### V：4 L + 2 T

```text
L evals/live/engines.py
L evals/live/fusion.py
L evals/live/evidence.py
L evals/live/__main__.py
T tests/test_live_fusion_groups.py
T tests/test_live_ledger.py
```
