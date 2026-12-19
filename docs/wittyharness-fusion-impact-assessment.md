# WittyHarness 与 WittyFusion：全链路修正评估

> **历史评估，非现行规范。** 身份、恢复、错误分类与验收按[第八版计划](architecture-completion-plan.md)及后续裁定执行。`wittyharness` 是运行引擎，只在引擎字段兼容 `chatgpt`；来源、模型 ID 和历史作者不批量改名。L1 检查席可有 `main` 角色。新错误使用 `WittyError` 和[原因码表](error-codes.md)，不能用旧异常、展示文案或 HTTP 状态猜是否已投递。下列规模、路径与例子只解释评估基线。

基线：`dev · 5a5c5dc`，2026-12-10。本文是静态影响评估，不是实施记录。没有访问用户存档、查凭证、运行产品测试或调用真实模型。

## 1. 结论与规模

**目标是一项完整的架构修正，不是几组可选补丁。** 现在同一个 `chatgpt` 既能指自有会话引擎，又能指订阅供应商；同一个 `ChatGPTError` 既承载登录失败，又承载本地检查点和原生专家故障。要修的是这两处职责混用，从身份产生、绑定、落盘、恢复，到请求、计量、错误展示和诊断都按同一套契约工作。**所有工作域和最终验收都必做；拆分仅为实施、审查和回滚，不是分档交付。**

| 必做工作域（同一路径只计一次） | 生产文件 | 测试文件 | 在线评测工具 | 小计 |
|---|---:|---:|---:|---:|
| A. 恢复与诊断：从异常源、Python 服务到桌面用户提示 | 12 | 7 | 0 | 19 |
| B. 推理、Fusion 与存储错误契约；取证、派工、回滚和重试 | 29 | 10 | 0 | 39 |
| C. 引擎身份、旧档、交接、设置、记忆、Hook 与前端协议 | 44 | 13 | 0 | 57 |
| V. 真实矩阵、重开续发、请求计量和累计总账 | 0 | 2 | 6 | 8 |
| **整体估算基准** | **85** | **32** | **6** | **123** |

**范围口径：** 附录列出 123 个基线中已存在、需要修改或联调/回归的唯一文件，不是承诺产生 123 个文件的 diff。与上一版 81 个相比，新增 **30 个生产路径、10 个测试路径、2 个评测路径**；其中既有原来未归类的直接命中，也有只通过共享类型、设置、行键或错误传递串起来的调用方。另有 10 个直接命中属于供应商或账号协议的保留对照，见 §2，不算成要迁移的文件。新建类型/测试模块、生成的包、运行证据和本文均不在上述计数内。

**唯一交付判据：** 在同一个最终候选提交上，§4 的领域边界、§5 的旧档与回滚、§6 的五组真实模型和负例均有证据。只换名字、只有本地全绿、只改善提示或只有五组模型首轮成功，都不能结项。原会话根因与新版通用恢复是两条证据，不能相互替代。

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

**直接命中的处置：** 67 个生产文件中，57 个进入附录 P，另外 10 个列在下表。附录其余 28 个 P 来自调用与数据流补查，不是凑出来的关键词命中。这里的“保留”指语义必须维持，并非免测；混合职责的文件（例如 `openai/responses.py` 也被 API 适配器复用）放入联调清单，而不整文件豁免。

| 保留对照（相对目录 + 文件名，共 10 个） | 为什么不改成 WittyHarness |
|---|---|
| `core/provider/openai/`：`accounts.py`、`directory.py`、`oauth.py`、`plan_transport.py`、`subscription.py` | 真正的 Plan 账号、模型目录、OAuth、传输和订阅；仍要按实际登录/推理来源显示错误。 |
| `desktop/frontend/src/components/`：`ProvidersPage.tsx`、`fusionModels.ts`、`modelMenu.ts` | 供应商页、Plan 速度档和账号入口的 `source="chatgpt"` 是供应商身份。测试确认非 Plan 不会得到对应能力。 |
| `desktop/setting/plan_panel.py`、`desktop/ui/page_bootstrap.py` | `chatgpt.*` 登录命令和账号快照是对外的账号协议，不是会话引擎键。 |

**实施时如何防漏：** 除复跑下面的直接扫描，再查 `RequestNotSent` / `request_refused` 的退费与重试消费者、`row_id` / `engineOfSession` / `engineOfSource` 的身份消费者，以及 `MEMORY_ENGINES` / `OWN_LOOP` / `chatgpt_autonomy` 等设置、Hook 和语言入口。前端还需用类型检查找不带引号的对象键。对新命中逐条标记“改为领域契约 / 旧格式边界兼容 / 确属供应商”，未能归类就不能关闭该项。109 个检索命中的测试并非全部要改，但全量套件均须运行；不能把附录中的定向测试当作全量。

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

### 跨层契约与责任

| 链路 | 谁产生事实、谁消费 | 实施后禁止的捷径 |
|---|---|---|
| 身份与能力 | 会话引擎注册处规范化 `engine_id`；团队保存模式和冻结席位；模型目录/绑定提供 `provider_source`、模型、权限能力。历史索引、Hook、记忆、UI 从各自字段读取 | 不从模型显示名猜供应商，不以“不是 API”推断套餐，不用供应商名选择本地读写权限；来源未知就显示未知。 |
| 旧键与存储 | 读入端按字段转换旧值；旧行键、原生 ID、归档连接、账号/历史作者和账户命名空间保持原意。内存一份规范身份，出站由对应序列化器编码 | 不全库替换 `chatgpt`，不复制账号、不重签历史作者，不借身份别名跳过冻结模型校验或新建第二条会话。 |
| 执行与计费 | 发请求的适配器报告发送阶段和用量；Fusion 工单、检查点与预算层据此阻止重放或释放预留；展示层不决定重试 | 没有送达证明不能按“没发”退费；没有完整用量不能按零结账；换异常类型不能触发改派。 |
| 诊断与页面 | 出错的领域产生原因码，例如 `fusion.restore.model_mismatch`、`session.checkpoint.write_failed`；服务端记录可检索的脱敏诊断条目，页面保留原有安全提示并带短原因码 | 不向页面转发 Python cause/完整 stderr，不用登录字典解释供应商推理码。不能仅加 `log.exception` 就宣称打包版可诊断。 |

两个容易遗漏的边界：`core/extension/customization.py:115–119` 与 `core/prompt/language.py:30–31` 靠引擎键防止重复注入；迁移后自有会话只注入一次，独立原生引擎不漏注入。`desktop/ui/service.py:158–164` 只把格式化文本返给页面，`desktop/ui/serviceClient.ts:43–45` 会消费后台 stderr 而非保存；须在隔离的**成品重开后**还能按原因码核对诊断，同时验证没有保存文件正文、供应商原文或认证材料。

## 5. 实施、兼容和撤回顺序

1. **先冻结整体契约和失败样例。** 在隔离项目生成旧版合法存档，以及结构损坏、非法 `enabled`、模式冲突和真正主模型不匹配的样例；复现“发送 → 保存 → 关闭进程 → 重开 → 第二轮”。保存基线中的分类、回执、存档摘要和发送次数；同时指定各类源端与消费端共用的原因码、发送状态、身份键及兼容编码。A/B 的新错误和 C 的新身份都按该契约实现，不在 UI 写临时特判代替后台改造。
2. **B 按生产者与消费者一起切换。** 先让展示与收尾同时识别新旧类型，再切换抛出端；分开本地拒绝、发出后中断、可证实供应商拒绝及未知用量。特别核对派工前回滚、暂停/精确恢复、停止 Main 后的专家、讨论与取证预算。`core/fusion/detail_seat.py:170–176` 仅在确认未发送时退回调用计数。这项语义不得随改名改变。共享 HTTP/流解析不是自动改名对象，必要时在适配器边界转换；保留不可信正文和凭证的脱敏保护。
3. **C 先兼容读，再规范运行时身份。** 集中把旧 `engine` 映射成新值，但引擎注册和监听只注册一次，避免双监听、重复事件或关闭两次。保留已发布的 `cg:` 行键和原生会话键；用同一行和逻辑归档接回，不生成第二条历史。`archive_segment()` 现有的 `fusion` / `gpt` / `wittyharness` 和连接身份有自己的含义，**不等同于 `Session.engine`**；无需重写既有 manifest。模型前缀、账号设置、API 密钥、存档目录均不做全局替换。逐个检查 Python → 桌面桥 → TS 联合类型 → 缓存 / 侧栏 → 重开路径，来源未知时不推测计费账户。
4. **双向兼容与撤回演练。** 发布格式选用“运行时规范化 + 兼容已有落盘与行键”；旧引擎值仅允许出现在兼容读写器中。用隔离副本验证“旧版写 → 新版读、续发 → 旧版再读”，对照归档身份、工单和发送次数。另测新会话由新版连续跨进程恢复；如必须引入新字段，旧版必须能忽略或由兼容编码还原。无法回读就阻断发布，不能以人工改原档或清缓存作为迁移步骤。
5. **合并后一次验收。** 评测工具和历史夹具可在实现期间准备；最终 A/B/C/V 必须在同一候选代码上对账。当前 `evals/live/fusion.py:56–72` 只有四个后端轮换，`run_group` 的入口是单次打开并发送。使用最终构建验证进程级重开；修改恢复、取证、传输、选席或计量后，旧候选提交的相关回执作废并补验。不得把中间提交、替身或旧在线成绩拼成最终通过。

**整体排期估算（非承诺）：** 一位熟悉项目的工程师，整体契约与隔离复现约 1–2 工程日，错误/派工/诊断链约 3–5，身份/兼容/桌面链约 3–5，成品回滚演练、真实矩阵工具与证据核对约 2–4；合计约 **9–16 工程日**。相比上一版 6–12，新增的是跨层消费者核对、旧版回读、打包版可诊断和全链路验收，不是改名本身。此为工程工作量，不是上线日期，不含供应商等待、未结请求人工核实、无法复现的旧故障进一步取证。出现阻塞应报告剩余影响，不以缩减目标结项。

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

**总验收清单（同一候选提交，缺一项就标记未完成）：**

- **边界审计：** 共同层不得产生供应商专属异常来表达非供应商故障。对仍需调用 Plan 适配器的混合模块逐函数核对，不能整文件豁免。检查 Python 的抛出、捕获、传播和 TS 的权限、来源、未知值分支；记录每处旧标识为什么该迁移或保留。
- **旧档与取证分别复现：** 用合成旧档证明合法输入恢复、损坏或不匹配时精确拒绝并保持原字节；保留截图故障是否已精确复现的单独结论。用同一份真实文件检验 `get_detail`：分别处理空/截断/非 JSON、错引、缺席和预算耗尽；只有本次只读席实际读取并核对过的行能放行。解析失败不得伪装成模型不支持或已完成。原个案没有证据仍列未决，不宣称修好。
- **完整回归：** 旧版写/新版续发/旧版回读、记忆开关和 Hook 不重复、服务端原因码可查且不泄露、供应商登录与额度提示仍正确；静态检查、全量测试、隔离真窗、成品烟测留存结果。
- **真实多后端：** 上表五组逐格核对实际 L1/L2/L3，记录重开后的新请求和无重复派工。每组有用量回执、累计账可核对；任何一组未跑、缺回执或用替身，只能报该组未验证，不能以其他组抵扣。

## 附录：123 个实施与回归候选文件（仅指当前基线已有路径）

下面是按责任指定的工作清单，不是把搜索出的文件全部改一遍。`P` 是生产变更/联调点，`T` 是优先补测或复跑的测试，`L` 是在线评测工具。后续拆出新模块时，以最终实际差异更新估算。

### A：12 P + 7 T

```text
P desktop/ui/command_bridge.py
P desktop/ui/project_panel.py
P desktop/ui/service.py
P desktop/ui/service_entry.py
P desktop/ui/serviceClient.ts
T tests/test_electron_service.py
T desktop/frontend/check/electron-transport.test.mjs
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

### B：29 P + 10 T

```text
P core/provider/openai/responses.py
P core/harness/backend_change.py
P core/fusion/detail_dispatch.py
P core/fusion/detail_evidence.py
P core/fusion/turn_flow.py
T tests/test_fusion_detail_dispatch.py
T tests/test_fusion_detail_flow.py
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

### C：44 P + 13 T

```text
P core/extension/customization.py
P core/memory/learn.py
P core/prompt/language.py
P desktop/frontend/src/components/MemoryPage.tsx
P desktop/frontend/src/components/Settings.tsx
P desktop/frontend/src/lib/starmap.ts
P desktop/setting/fusion_panel.py
P desktop/setting/profile.py
P desktop/ui/import_panel.py
P core/session/native_handoff.py
P core/session/replacement.py
P desktop/frontend/src/lib/sessionSettings.ts
P desktop/ui/browse_session.py
P desktop/ui/memory_view.py
P desktop/ui/tab_release.py
P core/session/masking.py
P desktop/setting/engine_values.py
P desktop/setting/preferences.py
P desktop/frontend/src/lib/memory.ts
P desktop/frontend/protocol.ts
T tests/test_customization.py
T tests/test_language.py
T tests/test_app_import.py
T tests/test_session_switch_intent.py
T desktop/frontend/check/starmap.test.mjs
T tests/test_app_sidebar_e2e.py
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

### V：6 L + 2 T

```text
L evals/live/ledger.py
L evals/live/wire.py
L evals/live/engines.py
L evals/live/fusion.py
L evals/live/evidence.py
L evals/live/__main__.py
T tests/test_live_fusion_groups.py
T tests/test_live_ledger.py
```
