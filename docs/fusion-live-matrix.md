# Fusion 真实验证（evals/live）

`python -m evals.live <fusion|single|goal|context|compact|mask> [--group|--backend] --profile <用户资料目录>` 是显式开启的真实入口，
经受管测试运行器在前台运行。它只用本机已登录的凭据（Plan 与 Grok 只把刷新后的令牌写回各自的登录记录），
每个生成请求发出前在 `sandbox/live-budget.sqlite` 预留 50 万并在完整终止回执后结清；没有回执的预留挂起并阻断之后的请求
（本轮硬上限 1 亿 Token）。证据写到 `WITTYCODE_TEST_EVIDENCE`，只含代码与类型、合成暗号、相对路径，不含凭据和供应商原文。

下表是 12 月 7–8 日的四后端试验，不是第八版 V9 的整套验收。再次运行前以只读方式核对原累计总账，`open` 或 `unreceipted` 非空即停。Devin 普通与受控席均在 `session/prompt` 发出前预留；合并回合按不同消息的 `turn_stats` 结算，回放不重复记账，缺失或冲突的回执保留预留。未获授权不要运行真实入口。

[第八版五组（§6）](wittyharness-fusion-impact-assessment.md)在 `evals/live/fusion.py` 的 `V9_GROUPS` 中单列。离线测试用完整池核对默认排席；模型目录须列出 `gpt-6.2-astra`，不以旧版 Astra 代替。实跑时须另核实际绑定、工单标记、新进程重开、第二条只发送一次和未重派。旧 `fusion --group` 只跑一轮，不作为五组验收入口。

## 后端（本轮）

| 后端 | 型号 | effort |
|------|------|--------|
| `plan` | `gpt-6.1-terra` | `low` |
| `devin` | SWE 2.1（目录 ID `swe-2-1-medium`，思考档可选 low…max） | `low` |
| `api` | `deepseek-flash`（DeepSeek 官方端点，Responses 协议） | `low` |
| `grok` | `grok-4.7`（订阅） | `low` |

OpenOX 和 Factory 不在本轮。

## 分组（`evals/live/fusion.py`）

- `matrix-<main>`：四个后端各当一次 Main；L2、L3 候选池都含全部四个后端，按配置顺序轮转，四次运行中每个后端在 L2、L3 各被选中一次。
  一个目标拆成两个任务（L2 写 `notes/l2.txt`、L3 写 `notes/l3.txt`），Main 连续推送两个任务、让它们同时运行。
- `select-quality`：两席位都按质量优先，由 profile 决定选择。
- `adaptive`（Plan 当 Main、DeepSeek 当专家）与 `adaptive-deepseek`（DeepSeek 当 Main、Plan 当专家）：每段步数额度 1 起，记录每段
  `task_budget` 额度、步数、暂停检查点与 resume。
- 判定：每个任务的每次已发出运行都正式结束且完成、Main 读到被通知的轮次、每任务一个绑定、席位与预期选择一致、文件内容正确。
  发出前被拒的空派发（void，无轮次）留在证据里，不算运行。

## 2026-12-07 结果

| 项 | 结果 | 说明 |
|----|------|------|
| matrix-plan | 真实通过 | L2 Devin、L3 DeepSeek |
| matrix-api | 真实通过 | L2 Grok、L3 Terra；DeepSeek 当 Main，最后一次运行通过 |
| matrix-grok | 真实通过 | L2 Terra、L3 Devin |
| matrix-devin | 真实通过（第二次） | L2 DeepSeek、L3 Grok；第一次 DeepSeek 专家的一条 shell 被只读命令规则拒绝，正式结果按规则记为失败 |
| select-quality | 真实通过 | 质量优先两席都选 Terra；之后一次重跑因 Terra 流约 10 分钟无终止回执被取消（第 624 笔，按"忽略、重来"豁免，预留照计） |
| adaptive | 真实通过 | 额度 1→2→4，两次暂停、两次 resume，第三段完成，绑定不变 |
| adaptive-deepseek | 真实通过（372d742） | DeepSeek 当 Main：通知改为 `work_order_notice` 工具结果后，额度 1→2→4、两次暂停、两次 resume、完成 |
| context（DeepSeek→Terra） | 真实通过 | 窗口 1,049,000→500,000，第二轮完成 |
| goal（plan、api） | 真实通过 | |
| single（plan、devin、api、grok） | 真实通过 | |

2026-12-07 第二批（372d742，通知改为工具结果、Main 自己做计划、被拒步骤只算该步失败）：adaptive-deepseek、matrix-api、
select-quality、adaptive、matrix-devin 真实通过，四组都用 `work_order_notice` 等通知。matrix-plan、matrix-grok、goal-api 最近一次真实通过是在
通知改为工具结果、但尚未声明 `work_order_notice` 工具的那版代码上。

已解决：DeepSeek 的 Responses 端点在一条新消息（原先的开发者通知）结束一段后，要求这段里每一步都带推理，而它自己有的步骤不返回推理；
通知改为工具结果后不再开启新消息。

2026-12-07 最终代码上的全量重跑（最后一次改动之后）：matrix-plan、matrix-grok、matrix-devin、context、goal（plan、api）、
single（plan、devin、api、grok）真实通过；adaptive-deepseek、matrix-api、select-quality、adaptive 在 372d742 上真实通过。
证据里新增 `efforts`，各后端均为 `low`（含 Devin）。账本 11,145,735 / 1 亿，无挂起。

## 2026-12-08 自动压缩（`compact --backend astra`，2da29e8）

新会话的日志不发请求直接填入一段编码对话（读日志的工具调用和结果），按应用自己的估算填到窗口约 89%；然后问两题：
开头给的暗号，和中间几百个服务里某一个的端口。判定读引擎与供应商用量，不读模型自述。

| 项 | 结果 |
|----|------|
| 模型 | `gpt-6-astra`，`low`；模型列表给的窗口 272,000 |
| 压缩前 | 估算 238,019（窗口的 87.5%），第一笔请求是摘要请求，非退化摘要 |
| 压缩后第一轮 | 供应商实测上下文（输入+输出）21,748（窗口的 8.0%；估算 16,912 + 指令工具 4,516） |
| 最大实测上下文 | 21,988，没有请求超过窗口 |
| 开头暗号 | 答对，未用工具（摘要保留了） |
| 中间端口 | 答对，调用两次 `recall_history` 从存档取回 |
| 用量 | 5 笔请求共 332,935；账本 11,478,670 / 1 亿，无挂起 |

## 2026-12-08 遮蔽旧工具输出 A/B（`mask --backend astra`，43fd495）

同样四轮各跑一次，遮蔽开（默认：保留最近一轮之外 1 轮、10% 触发）和关：第 1 轮用命令打印 a.log、b.log（各约 56K 字符），
第 2、3 轮各打印一个，第 4 轮问 a.log 里某条报错的请求号。判定读供应商用量和对话记录。

| 项 | 遮蔽开 | 遮蔽关 |
|----|------|------|
| 第 4 轮前的遮蔽边界 | 6（第 1 轮两条结果已遮） | 0 |
| 第 4 轮首个请求的输入 | 58,568（缓存 3,712） | 112,526（缓存 112,384） |
| 第 4 轮答对 | 是（用 Grep 重新查了一次） | 是（直接从上下文答） |
| 四轮合计 Token | 551,668 | 546,914 |

结论：遮蔽后上下文减半，之后每个请求都小约 54K；但这一轮前缀变化导致缓存未命中，并多了一次查找，
所以只有四轮时合计没有省下（按缓存价算反而略贵）。收益在遮蔽之后还有多轮对话时才体现。用量 1,098,582；
账本 12,765,197 / 1 亿，无挂起。另有一次失败运行（模型想用命令统计行数、等待批准而超时，119,343）和一次
无效运行（文件工具只读了首行、没触发遮蔽，68,602），已改提示词。

## 2026-12-08 程序派 QS 检查（`fusion --group checks`，4cba52f）

Main 与 L2 都是 Plan 的 `gpt-6.1-terra`，L3 是 DeepSeek Flash。Main 计划一个写入任务并声明 `"checks": ["qs"]`，
不自己派检查。

| 项 | 结果 |
|----|------|
| 写入任务 | L2 Terra 完成，`notes/status.txt` 内容正确 |
| QS 检查 | 程序在任务完成后自动启动，座位 L3 DeepSeek（不是作者的 Terra），正式结果 completed |
| review | status passed，model DeepSeek-Flash-0，author_model gpt-6.1-terra；两边 iindex 为空（这个配置目录里没有模型画像） |
| Main | 收到两条通知并读了两份结果，自己没有 join/push 检查 |
| 用量 | 17 笔请求 96,768；账本 12,861,965 / 1 亿，无挂起 |
