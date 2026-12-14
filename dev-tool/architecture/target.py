# --------------------------------------------------------------------------
# Info      :   Target layout of the architecture completion: every changed file and its destination.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-10
# Guide     :   docs/architecture-completion-plan.md; build.py renders this into the review HTML.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Where each current file goes. Files not listed keep their path.

The residue check of the migration reads the same table, so a source path listed here must not exist
after its phase, and no import may name it.
"""

from __future__ import annotations

BASELINE = "33782ea"

GROUPS: dict[str, tuple[str, str]] = {
    # target directory: (category, what belongs there)
    "core": (
        "核心 · 共享工具",
        "与具体子系统无关的共享工具：文件锁、敏感文本、DPAPI、进程启动等。",
    ),
    "core/error": (
        "错误与日志",
        "所有错误的公共基类、错误码定义（codes.json）、返回结构和本地错误日志。",
    ),
    "core/provider": (
        "Provider · 中立契约",
        "各后端共同遵守的接口（contracts）、中立模型描述、推理事件、来源注册表。Fusion 和 Harness 只经这里使用 provider。",
    ),
    "core/provider/common": (
        "Provider · 共享协议件",
        "与后端无关、被多个后端共用的线路协议：HTTP、SSE、Responses、Anthropic Messages、Chat Completions、Bedrock、请求路由。",
    ),
    "core/provider/acp": (
        "Provider · ACP 协议",
        "Agent Client Protocol 客户端：stdio JSON-RPC、连接、会话、回合、事件、历史回放。面向协议，不属于特定后端。",
    ),
    "core/provider/chatgpt": (
        "后端 · ChatGPT Plan",
        "GPT Plan（自有循环）：账号、登录、模型目录与速度档、传输、专属错误 GPTPlanError。",
    ),
    "core/provider/api": (
        "后端 · API Key",
        "API Key 供应商（自有循环），包括 OpenAI Key 的 Responses 路线：配置与密钥、模型目录、传输、错误。",
    ),
    "core/provider/grok": (
        "后端 · Grok 订阅",
        "Grok 订阅（自有循环）：Grok Build SDK 官方 OAuth 登录、账号、模型目录、传输、专属错误 GrokPlanError。",
    ),
    "core/provider/devin": (
        "后端 · Devin",
        "Devin（外部循环，经 ACP）的专用薄兼容：CLI 发现、账号、模型、引擎、会话配置、权限映射、受控执行。",
    ),
    "core/provider/factory": (
        "后端 · Factory",
        "Factory（外部循环，经 ACP）的专用薄兼容：CLI 发现、账号、模型、引擎、会话配置、权限映射、受控执行。",
    ),
    "core/provider/antigravity": (
        "后端 · Antigravity",
        "Antigravity（外部循环，经 ACP，agy acp）的专用薄兼容：CLI 发现、账号与登录引导、模型、引擎、会话配置、权限映射、受控执行。",
    ),
    "core/harness": (
        "Harness · 自有循环",
        "自有模型循环、工具授权、压缩、标题与侧请求；自有循环的错误 WittyHarnessError。",
    ),
    "core/fusion": (
        "Fusion · 门面与错误",
        "对 session / desktop 的唯一入口，以及 WittyFusionError。",
    ),
    "core/fusion/team": (
        "Fusion · 团队",
        "团队开关、策略、专家注册表、专家记录与展示、阶段开关、命名预留。",
    ),
    "core/fusion/catalog": ("Fusion · 专家目录", "版本化专家目录、存储和身份。"),
    "core/fusion/context": ("Fusion · 上下文", "专家初始上下文、首包、项目地图。"),
    "core/fusion/routing": ("Fusion · 选席与路由", "席位和模型选择、检查席选择、路由。"),
    "core/fusion/reference": ("Fusion · 参考数据", "外部基准与价格参考，供选席使用。"),
    "core/fusion/plan": (
        "Fusion · 计划",
        "规划事实契约、计划初始化与挂接、依赖图、复杂度、冻结单元快照。",
    ),
    "core/fusion/task": ("Fusion · 工单", "V1.2 六个接口和工单的准备、授权、执行、结算。"),
    "core/fusion/check": (
        "Fusion · 检查与验收",
        "Runner / QualitySampler 检查、结论、验证计划、交付核对。",
    ),
    "core/fusion/turn": (
        "Fusion · Main 回合",
        "把工单、证据、工具绑定到一个 Main 回合，候选答复与收尾。",
    ),
    "core/fusion/tool": ("Fusion · 工具契约", "Fusion 工具的名称、声明和工单签名。"),
    "core/fusion/budget": ("Fusion · 预算与观测", "步数、用量、指标和专家观测。"),
    "core/fusion/recovery": (
        "Fusion · 恢复",
        "团队恢复校验、恢复决定、授权与游标账本、续接、中断阶段证据对账。",
    ),
    "core/fusion/discussion": ("Fusion · 讨论与取证", "讨论席和只读取证。"),
    "core/fusion/native": (
        "Fusion · 原生席位守卫",
        "Fusion 自己的原生席位部分：工具桥、报告与路由提交守卫、席位绑定；许可请求按 Main 档位裁决，不设工具白名单。会话传输在 provider。",
    ),
    "core/fusion/drive": ("Fusion · Drive", "主模型和专家共享的本地存储。"),
    "core/session": (
        "Session · 服务核心",
        "逻辑会话服务、会话状态、自有引擎、计划模式、侧请求、标题。",
    ),
    "core/session/archive": (
        "Session · 归档",
        "追加式事件归档：卷、清单、索引、绑定、镜像、读写原语。",
    ),
    "core/session/checkpoint": ("Session · 检查点", "存档编码、索引、修复和写入。"),
    "core/session/storage": ("Session · 存储额度", "托管数据额度、计量和回收。"),
    "core/session/summary": ("Session · 摘要与交接", "手动压缩、交接摘要的协调与发布。"),
    "core/session/turn": (
        "Session · 回合执行",
        "单个回合的记录、执行、准入、生命周期、取消与屏蔽。",
    ),
    "core/session/input": ("Session · 输入", "消息准入、排队、引导和回执。"),
    "core/session/binding": ("Session · 绑定", "逻辑会话与执行绑定、切换、替换、原生交接、身份。"),
    "core/session/record": (
        "Session · 存档记录",
        "已存会话、行、回放、导入目标、分页投影、工具输出、历史绑定。",
    ),
    "core/session/meter": ("Session · 计量", "上下文用量、Token 统计、输出速度。"),
    "core/session/view": ("Session · 转写视图", "转写视图模型、事件折叠、回合投影。"),
    "core/session/goal": ("Session · 目标", "/goal 目标及其执行。"),
    "core/session/recall": ("Session · 召回", "按需召回归档原文及其预算。"),
    "core/tool": ("工具", "内置工具。"),
    "core/extension": ("扩展", "技能、插件、Hooks、MCP、连接器。"),
    "core/prompt": ("提示词", "指令、语言规则、输入输出编码。"),
    "core/memory": ("记忆", "共享记忆。"),
    "core/importer": ("导入", "外部历史导入。"),
    "desktop": ("桌面 · 装配", "桌面 Python 服务的装配入口与侧栏组合。"),
    "desktop/setting": ("桌面 · 设置", "桌面设置与各设置面板。"),
    "desktop/localization": ("桌面 · 本地化", "多语种词表（含 error.* 错误文案）。"),
    "desktop/sandbox": (
        "桌面 · 沙箱",
        "独立 OS 沙箱原型（Windows MXC、Linux bubblewrap、macOS Seatbelt），尚未接入；本计划不移动，接成写入边界时按 L7 移到 core/（前提见完成计划 §5.13）。",
    ),
    "desktop/ui": ("桌面 · 包", "Electron 宿主和私有 Python 桌面服务。"),
    "desktop/ui/host": (
        "桌面 · Electron 宿主",
        "主进程、preload、命令表、服务客户端、原生动作、媒体协议、网页预览、窗口几何、错误日志。",
    ),
    "desktop/ui/service": ("桌面 · 服务", "私有管道服务、命令桥、装配接线、平台适配、错误转换。"),
    "desktop/ui/session": ("桌面 · 会话展示", "会话标签、控制、事件、展示、行、草稿。"),
    "desktop/ui/history": ("桌面 · 历史", "历史分页、面板、投影，专家历史与名册。"),
    "desktop/ui/page": (
        "桌面 · 页面投影",
        "首屏、增量、回合窗口、视图模型、缓存、工具与时间文案。",
    ),
    "desktop/ui/sidebar": ("桌面 · 侧栏", "侧栏列表与排序。"),
    "desktop/ui/media": ("桌面 · 文件与媒体", "文件定位与预览、图片、PDF、SVG、视频、提示音。"),
    "desktop/ui/panel": ("桌面 · 面板", "导入、记忆、项目面板。"),
    "workspace": ("工作区", "项目登记与路径范围。"),
    "config/agents/professors": ("身份配置", "迁移清单中的内置专家身份。"),
    "docs": ("参考文档", "迁移清单中的生成文档。"),
    "tests": ("测试与验收", "迁移清单指定的用例、协议替身和用例库，不含其他测试。"),
}

CHANGES: list[dict] = []


def _add(action, src, dst, why="", parts=None):
    CHANGES.append({"action": action, "src": src, "dst": dst, "why": why, "parts": parts or {}})


def move(src, dst, why=""):
    _add("移动", src, dst, why)


def merge(src, dst, why=""):
    _add("合并", src, dst, why)


def rewrite(src, dst, why=""):
    _add("重写", src, dst, why)


def split(src, default, parts, why=""):
    """``parts``: destination -> top-level symbols that go there; the rest goes to ``default``."""
    _add("拆分", src, default, why, parts)


def drop(src, replaced_by, why=""):
    _add("删除", src, replaced_by, why)


def new(dst, why):
    _add("新增", None, dst, why)


P, F, S, U = "core/provider", "core/fusion", "core/session", "desktop/ui"

# ---------------------------------------------------------------- errors and logs
new("core/error/__init__.py", "错误包入口。")
new(
    "core/error/base.py",
    "WittyError 公共基类：code、msg、detail、reason、domain、sent；to_payload() 输出 {ErrorCode, ErrorMsg, ErrorDetail}。",
)
new(
    "core/error/codes.json",
    "错误码与原因码的唯一定义：HTTP 风格的码、原因键、默认英文文案、对应的本地化键。",
)
new("core/error/codes.py", "读取并校验 codes.json；供 Python 抛错、文档生成和测试使用。")
new(
    "core/error/log.py",
    "本地错误日志：logs/error.YYYYMMDD.N.log，单文件 5 MB 换块，保留 7 天，按行追加并加锁，写入前脱敏。",
)
new(
    "core/harness/errors.py",
    "WittyHarnessError：自有循环的错误（推理、流、HTTP、检查点、归档、循环控制）。",
)
new(f"{F}/errors.py", "WittyFusionError、WittyFusionRestoreError（带 reason 和检查阶段）。")
new(
    f"{U}/host/errorLog.ts",
    "Electron 主进程写同一个错误日志：Python 崩溃、断连等 Python 记不到的错误。",
)
new("docs/error-codes.md", "由 core/error/codes.json 生成的错误码对照表；测试保证与 JSON 一致。")

# ---------------------------------------------------------------- provider: neutral layer
new(
    f"{P}/contracts.py",
    "各职责的 Protocol：Account、SignIn、Models、Transport、Engine、Session、GuardedRunner 等。",
)
new(f"{P}/model.py", "中立的 ModelInfo，取代用 ChatGPTModel 描述所有模型。")
rewrite(
    f"{P}/errors.py",
    f"{P}/errors.py",
    "只保留与后端无关的事实：发送阶段 sent、瞬时性判断；异常类移到各错误族。",
)
move(f"{P}/model_discovery.py", f"{P}/discovery.py", "改名：目录已表达 provider。")
move(f"{P}/protection.py", "core/protection.py", "DPAPI 也被插件连接器使用，不属于 provider。")
move(
    f"{F}/backends.py",
    f"{P}/sources.py",
    "后端注册表的唯一来源：后端 id、模型来源前缀、存档行前缀、显示名、能力（引导、撤回排队）。ROW_PREFIXES、MEMORY_ENGINES、各处 ENGINE_NAMES 和前端的 Engine 类型都从这里派生。",
)

# ---------------------------------------------------------------- provider: common protocol pieces
new(f"{P}/common/__init__.py", "共享协议件包。")
move(f"{P}/sse.py", f"{P}/common/sse.py")
move(f"{P}/openai/http.py", f"{P}/common/http.py", "chatgpt、api、grok 共用的 HTTP 客户端。")
move(
    f"{P}/openai/responses.py",
    f"{P}/common/responses.py",
    "Responses 线路：Plan、API Key、Grok 共用；统一为 build_body / read_stream / failure。",
)
merge(f"{P}/openai/input.py", f"{P}/common/responses.py", "Responses 的输入项编码。")
move(
    f"{P}/api/anthropic_messages.py",
    f"{P}/common/anthropic_messages.py",
    "统一为 build_body / read_stream / failure。",
)
move(
    f"{P}/api/chat_completions.py",
    f"{P}/common/chat_completions.py",
    "统一为 build_body / read_stream / failure。",
)
move(
    f"{P}/api/bedrock_converse.py",
    f"{P}/common/bedrock_converse.py",
    "统一为 build_body / read_stream / failure。",
)
move(f"{P}/api/aws.py", f"{P}/common/aws_sigv4.py", "AWS 签名。")
move(f"{P}/api/wire.py", f"{P}/common/route.py", "请求路由与各线路共用的小工具。")

# ---------------------------------------------------------------- provider: ACP protocol
move(
    f"{P}/jsonrpc.py",
    f"{P}/acp/jsonrpc.py",
    "stdio JSON-RPC 底座；Factory 改走 ACP 后只有 ACP 使用，不再单列 rpc/。",
)
move(f"{P}/ordered_rpc.py", f"{P}/acp/ordered.py", "按序投递应答和通知。")
merge(f"{P}/process_errors.py", f"{P}/acp/errors.py", "原生进程 RPC 错误并入 ACPError。")
rewrite(
    f"{P}/acp/errors.py",
    f"{P}/acp/errors.py",
    "ACPError：外部循环（Devin、Factory、Antigravity）经 ACP 的错误，带 backend 字段。",
)
move(f"{P}/acp/rpc.py", f"{P}/acp/connection.py", "ACP 连接：按会话路由、保活、关闭。")
move(f"{P}/acp/session_options.py", f"{P}/acp/options.py")
move(f"{P}/acp/wire_values.py", f"{P}/acp/values.py")
rewrite(
    f"{P}/acp/session.py",
    f"{P}/acp/session.py",
    "DevinController 改为通用 AcpSession，后端差异由 devin/、factory/、antigravity/ 的会话配置注入。",
)
move(f"{P}/acp/side_policy.py", f"{S}/side_policy.py", "所有引擎共用的侧问题工具。")
move(f"{P}/acp/account.py", f"{P}/devin/account.py", "Devin 账号（devin auth status）。")
merge(f"{P}/acp/cli.py", f"{P}/devin/locate.py", "Devin CLI 进程管理并入 CLI 发现。")
move(f"{P}/acp/locate.py", f"{P}/devin/locate.py")
move(f"{P}/acp/engine.py", f"{P}/devin/engine.py", "DevinEngine。")
split(
    f"{P}/acp/models.py",
    f"{P}/devin/models.py",
    {
        f"{P}/acp/options.py": [
            "option_of",
            "option_values",
            "current_value",
            "thought_levels",
            "model_entries",
        ]
    },
    "ACP 配置项解析留在协议包；Devin 模型目录和窗口解析进 devin/。",
)
split(
    f"{P}/acp/policy.py",
    f"{P}/devin/policy.py",
    {
        f"{P}/acp/values.py": [
            "CANCELLED",
            "SCOPED",
            "selected",
            "reject_option",
            "outcome_for",
            "option_views",
        ]
    },
    "ACP 许可结果留在协议包；Devin 权限档映射进 devin/。",
)

# ---------------------------------------------------------------- provider: ChatGPT Plan
move(f"{P}/openai/__init__.py", f"{P}/chatgpt/__init__.py")
move(f"{P}/openai/accounts.py", f"{P}/chatgpt/account.py", "ChatGPTAccount：登录记录、令牌。")
merge(f"{P}/openai/subscription.py", f"{P}/chatgpt/account.py", "账号切换并入账号。")
move(f"{P}/openai/oauth.py", f"{P}/chatgpt/auth.py", "ChatGPTSignIn：OAuth 登录流程。")
move(f"{P}/openai/jwt.py", f"{P}/chatgpt/jwt.py", "登录凭证校验的辅助模块。")
split(
    f"{P}/openai/models.py",
    f"{P}/chatgpt/models.py",
    {f"{P}/model.py": ["ChatGPTModel"]},
    "ChatGPTModel 改为中立 ModelInfo；Plan 模型目录、速度档留在 chatgpt/。",
)
merge(f"{P}/openai/directory.py", f"{P}/chatgpt/models.py", "PlanDirectory 并入 ChatGPTModels。")
move(f"{P}/openai/plan_transport.py", f"{P}/chatgpt/transport.py", "ChatGPTTransport。")
split(
    f"{P}/openai/errors.py",
    f"{P}/chatgpt/errors.py",
    {
        "core/harness/errors.py": ["ChatGPTError", "RequestNotSent"],
        f"{P}/common/http.py": ["error_from_body", "REFRESH_TERMINAL_CODES", "USAGE_LIMIT_CODES"],
        f"{P}/errors.py": ["request_refused"],
    },
    "登录与套餐错误改为 GPTPlanError（专属）；通用的 ChatGPTError / RequestNotSent 由 WittyHarnessError 取代。",
)
merge(f"{P}/openai/api_route.py", f"{P}/api/transport.py", "API Key 的 Responses 路线属于 api/。")

# ---------------------------------------------------------------- provider: API Key
move(
    f"{P}/api/backend.py",
    f"{P}/api/transport.py",
    "ApiBackend 改名 ApiTransport；失败映射统一到 api/errors.py。",
)
new(f"{P}/api/errors.py", "API Key 供应商的错误分类，产出 WittyHarnessError。")
move(f"{P}/api/store.py", f"{P}/api/account.py", "ApiAccount：供应商配置与密钥引用。")
move(f"{P}/api/entries.py", f"{P}/api/models.py", "ApiModels：模型能力记录与目录视图。")
merge(f"{P}/api/model_specs.py", f"{P}/api/models.py", "已核对的窗口规格。")

# ---------------------------------------------------------------- provider: Grok
split(
    f"{P}/grok.py",
    f"{P}/grok/account.py",
    {
        f"{P}/grok/auth.py": ["_verification_url", "_Tokens", "_tokens"],
        f"{P}/grok/models.py": ["_positive", "_effort", "_reasoning", "_Model", "_models"],
        f"{P}/grok/transport.py": ["inference_headers", "prepare_responses"],
        f"{P}/grok/errors.py": ["GrokError", "inference_failure"],
    },
    "一个文件六种职责，按统一文件名拆开；GrokError 改为专属的 GrokPlanError。",
)

# ---------------------------------------------------------------- provider: Devin (thin, over ACP)
rewrite(
    f"{F}/acp.py",
    f"{P}/acp/guarded.py",
    "通用的 ACP 受控执行（Devin、Factory、Antigravity 共用）改用 acp/ 客户端，不再访问 engine._client_factory；Fusion 侧守卫移到 fusion/native/guard.py。按 sessionId 记已下发的指令分段与工具索引摘要，只在首轮或变化时下发（F16）；回合中途引导走 acp/turn.py（P8）。",
)
new(f"{P}/devin/__init__.py", "Devin 后端包。")
new(f"{P}/devin/session.py", "Devin 的 ACP 会话配置：模式、权限、模型选项。")
new(f"{P}/devin/guarded.py", "Devin 受控执行的配置：守卫配置文件、模式、模型确认。")

# ---------------------------------------------------------------- provider: Factory (thin, over ACP)
new(f"{P}/factory/__init__.py", "Factory 后端包。")
split(
    f"{P}/factory.py",
    f"{P}/factory/models.py",
    {
        f"{P}/factory/locate.py": ["_registered_path_dirs", "_find_factory_cli"],
        f"{P}/acp/jsonrpc.py": ["FactoryLink", "FactoryClient", "EXEC_ARGS"],
    },
    "Factory 改走 ACP（droid exec --output-format acp）：自有 JSON-RPC 客户端删除，CLI 发现和模型目录留在 factory/。",
)
rewrite(f"{P}/factory_engine.py", f"{P}/factory/engine.py", "FactoryEngine 建在 acp/ 之上。")
rewrite(
    f"{P}/factory_session.py",
    f"{P}/factory/session.py",
    "只留 Factory 的 ACP 会话配置；会话逻辑由 acp/session.py 提供。上下文窗口在这里取；引导按 initialize 声明的 _meta.factory.promptWhileRunning 打开，删除现在写死的拒绝。",
)
drop(f"{P}/factory_history.py", f"{P}/acp/history.py", "历史回放改由 ACP 的 session/load 提供。")
move(
    f"{P}/factory_index.py",
    f"{P}/factory/index.py",
    "不启动 CLI 就能列出会话的本地索引。ACP 已声明 sessionCapabilities.list；第 4 阶段比较两者列出的内容和启动开销后决定是否删除。",
)
new(f"{P}/factory/account.py", "FactoryAccount：CLI 是否可用、是否启用、登录状态。")
new(f"{P}/factory/policy.py", "Factory 权限档到 ACP 模式的映射。")
rewrite(
    f"{F}/factory_guard.py",
    f"{P}/factory/guarded.py",
    "Factory 受控会话使用 acp/guarded.py，传入项目目录与启动环境。Fusion 侧由 fusion/native/guard.py 处理回执与许可；F12 取消旧的 Windows 写入围栏，不再启动独立的工具守卫进程。",
)

# ---------------------------------------------------------------- provider: Antigravity (thin, over ACP)
new(f"{P}/antigravity/__init__.py", "Antigravity 后端包。")
new(
    f"{P}/antigravity/locate.py",
    "agy CLI 发现：安装目录与 PATH；版本与 acp 子命令可用性探测。",
)
new(
    f"{P}/antigravity/account.py",
    "AntigravityAccount：登录状态与引导；ACP 报 -32000 Authentication required 时引导用户自己运行 agy acp --login。不读取、不保存、不转发凭据；GEMINI_API_KEY 只由用户自己的环境提供。",
)
new(
    f"{P}/antigravity/models.py",
    "模型目录：从 ACP 会话配置项读取，不写死模型名；ACP 客户端下只有 Gemini 系列；thinking 档位（Low / Medium / High / Extra / Max）映射。",
)
new(
    f"{P}/antigravity/engine.py",
    "AntigravityEngine 建在 acp/ 之上，只注入 agy 的启动参数与选项差异。",
)
new(
    f"{P}/antigravity/session.py",
    "agy 的 ACP 会话配置：cwd 用真实项目根、--add-dir、挂 HTTP MCP 时加 --process-per-session；按第八版不接沙箱。中途引导只认 agy 自己的 initialize 声明。",
)
new(
    f"{P}/antigravity/policy.py",
    "Antigravity 许可请求按 Main 当前权限档裁决（full 允许、ask 转 Main 界面、code 按调用类别），身份的工具上限在许可回调里体现；沙箱前不设写入围栏（F12）。",
)
new(
    f"{P}/antigravity/guarded.py",
    "Antigravity 受控执行的配置，建在 acp/guarded.py 之上：cwd 用真实项目根、保留原生工具（条款不允许剥空原生工具当裸模型用）；权限按 Main 透传，agy 自行放行的操作不另行拦截（F12）。",
)
new(
    "desktop/setting/antigravity_panel.py",
    "Antigravity 设置面板：CLI 路径与版本、登录状态与 agy acp --login 引导、启用开关、模型可见性。",
)
new(
    "tests/fake_agy.py",
    "假的 agy ACP 进程（协议握手、会话、回合、-32000 未登录分支），供 Antigravity 与 acp 契约测试复用。",
)

# ---------------------------------------------------------------- harness: general capabilities out of Fusion
move(f"{F}/title.py", "core/harness/title.py", "所有会话的首条标题请求；Fusion 只留预算钩子。")
split(
    f"{F}/summary.py",
    "core/harness/native_summary.py",
    {"core/harness/side_stream.py": ["seat_stream"]},
    "受控原生摘要并入 native_summary；按来源分派的无工具侧请求流独立为 side_stream。",
)
new(
    "core/harness/side_stream.py",
    "一次无工具的侧请求流：标题、讨论、取证、摘要共用，按模型来源经 provider 分派。第 2 阶段先从 summary.py 拆出，供取证（F6）使用，并在边界把旧 provider 异常转成原因码。",
)

# ---------------------------------------------------------------- fusion: subpackages
TEAM = [
    "assembly",
    "agent_team",
    "agent_model_selection",
    "team_edits",
    "continuity",
    "registry",
    "policy",
    "expert",
    "expert_view",
    "preferences",
    "reasoning",
    "gates",
    "title_job",
]
for name in TEAM:
    move(f"{F}/{name}.py", f"{F}/team/{name}.py")
for src, dst in [
    ("expert_catalog", "expert_catalog"),
    ("catalog_storage", "storage"),
    ("identity", "identity"),
]:
    move(f"{F}/{src}.py", f"{F}/catalog/{dst}.py")
new(
    "config/agents/professors/researcher.md",
    "第 5 个内置身份 Researcher（F13）：role worker、tools read, exec，用实验和证据回答研究与算法问题，不交付生产代码；专家目录的 research 工作类型改以它为上限；安装时随其他内置身份复制到用户目录。",
)
for name in ["inject", "first_pack", "map"]:
    move(f"{F}/{name}.py", f"{F}/context/{name}.py")
for name in ["router", "model_selection", "review_seat"]:
    move(f"{F}/{name}.py", f"{F}/routing/{name}.py")
new(
    f"{F}/routing/affinity.py",
    "身份亲和分层（F13）：剔除专属于其他身份的 L2 模型，按“身份相符 → 无亲和 → 其余非专属”给出候选子池，子池内仍由 model_selection 与 review_seat 原样排序；QS 检查按“L2 异厂商（先 QS 亲和）→ 全同厂商的 QS 亲和 → 按质量滑条转 L1／L3、异厂商优先”的顺序。不改效用公式与分档曲线。",
)
for src, dst in [
    ("profiles", "profiles"),
    ("profile_refresh", "refresh"),
    ("aa_catalog", "aa_catalog"),
    ("cognition_benchmark", "cognition_benchmark"),
]:
    move(f"{F}/{src}.py", f"{F}/reference/{dst}.py")
for src, dst in [
    ("planning", "planning"),
    ("plan_init", "plan_init"),
    ("plan_join", "plan_join"),
    ("plan_graph", "graph"),
    ("plan_complexity", "complexity"),
    ("verification_case", "verification_case"),
]:
    move(f"{F}/{src}.py", f"{F}/plan/{dst}.py")
for name in [
    "protocol",
    "job_store",
    "task_join",
    "task_push",
    "task_get_result",
    "task_assemble",
    "task_budget",
    "authorize",
    "prepare_order",
    "worker_order",
    "session_driver",
    "work_policy",
    "write_scope",
    "order_checkpoint",
    "order_evidence",
    "contract_receipts",
]:
    move(f"{F}/{name}.py", f"{F}/task/{name}.py")
new(f"{F}/task/types.py", "protocol 与 task_* 共用的回执和类型，拆掉 6 组互相 import。")
new(
    f"{F}/task/job_schema.py",
    "工单库结构版本与迁移（§8.1）：PRAGMA user_version，0.4.0 的库视为第 1 版；第 2 版（delivery_baseline、usage_ledger）、第 3 版（user_limits、handoffs、observations、watch_reports）、第 4 版（task_identity）只新增表，不改 11 张旧表，0.4.0 照常读写；迁移在一个事务里完成，失败回滚。",
)
for src, dst in [
    ("checks", "checks"),
    ("check_verdict", "verdict"),
    ("review", "review"),
    ("artifacts", "artifacts"),
]:
    move(f"{F}/{src}.py", f"{F}/check/{dst}.py")
for src, dst in [
    ("main_orders", "main_orders"),
    ("main_turn", "main_turn"),
    ("turn_flow", "flow"),
    ("turn_finish", "finish"),
    ("turn_tools", "tools"),
    ("candidate", "candidate"),
]:
    move(f"{F}/{src}.py", f"{F}/turn/{dst}.py")
for src, dst in [
    ("tools", "declarations"),
    ("tool_contract", "contract"),
    ("work_order_tools", "work_order"),
]:
    move(f"{F}/{src}.py", f"{F}/tool/{dst}.py")
for src, dst in [("step_budget", "step"), ("case_budget", "case"), ("metrics", "metrics")]:
    move(f"{F}/{src}.py", f"{F}/budget/{dst}.py")
move(
    f"{F}/observer.py",
    f"{F}/budget/watch.py",
    "专家观测代码（F8，已定接入；类名 Watch，与 Observer 身份 config/agents/professors/observer.md 分开命名）：只保留重复调用与卡住判定，作为预算续派的刹车；自有循环经 command_call、原生席位经 acp/events 喂入；卡住判定的两次模型请求用 Observer 身份的说明；报告后在两次工具调用之间暂停，记 fusion.observer.*，冻结计划产生 U08；不自动续派。",
)
for src, dst in [
    ("recovery", "restore"),
    ("recovery_decisions", "decisions"),
    ("recovery_ledger", "ledger"),
    ("resume", "resume"),
    ("manual_resume", "manual"),
]:
    move(f"{F}/{src}.py", f"{F}/recovery/{dst}.py")
move(
    f"{F}/checkpoint_evidence.py",
    f"{F}/recovery/checkpoint_evidence.py",
    "异常退出的证据对账（F10，已定接入）：恢复团队后对中断的冻结阶段调用 reconcile，只读，不启动专家；事后观察的规则也供 V1.2 工单的 lost_order 使用。",
)
new(
    f"{F}/recovery/lost_order.py",
    "V1.2 工单重启后丢失句柄时的对账：读绑定专家的私有会话存档，已结束的回合按存档重建正式结果，中途断的记事后观察并以 fusion.order.lost_run 失败；不重发，计划不再卡在 409。",
)
new(
    f"{F}/task/handoff.py",
    "预算收尾的固定格式（F11）：额度用完后主机先打断子代理，再发收尾提示词并强制只能调用 budget_handoff（固定兜底，上限 600 秒，不计入预算），专家在其中提交已完成、未完成、下一步、证据引用和还需要的步数；主机校验后写进 Drive 与正式结果（paused，budget.steps / seconds / tokens），Main 据此重算并自动派回同一 task id 的同一专家。默认没有硬上限，只认用户在对话里显式指定的上限。",
)
for name in ["debate", "debate_bridge", "detail_dispatch", "detail_seat", "detail_evidence"]:
    move(f"{F}/{name}.py", f"{F}/discussion/{name}.py")
new(
    f"{F}/discussion/detail_query.py",
    "取证查询（F6）：结构化查询 list、read、search、tree、search_under 的执行；读取边界与 Main 一致（项目内、受保护路径除外）；文件清单每个 Get Detail 回合只建一次（来源同 core/tool/file_inventory.py），内容按回合缓存，递归查询必须给出目录；每次递归搜索记覆盖记录，否定结论须引用完整覆盖。",
)
move(
    f"{F}/acp_server.py",
    f"{F}/native/tool_bridge.py",
    "给原生进程用的私有 MCP 工具桥（Devin、Factory、Antigravity 共用）；调用按 Main 当前权限档裁决（F12）。",
)
new(
    f"{F}/native/guard.py",
    "原生席位的报告与路由提交守卫（来自 acp.py、factory_guard.py 的 Fusion 部分）；不再按工具白名单拒绝原生工具，许可请求按 Main 档位裁决（F12）。",
)
merge(f"{F}/native_seat.py", f"{F}/native/seat.py", "席位绑定到 provider 的 GuardedRunner。")
merge(
    f"{F}/factory_seat.py",
    f"{F}/native/seat.py",
    "Factory 席位与通用席位合并；改为持久 ACP 会话，不再每轮新起进程、重放全部历史（F16）。",
)
for d in [
    "team",
    "catalog",
    "context",
    "routing",
    "reference",
    "plan",
    "task",
    "check",
    "turn",
    "tool",
    "budget",
    "recovery",
    "discussion",
    "native",
]:
    new(f"{F}/{d}/__init__.py", f"Fusion {d} 子包。")

# ---------------------------------------------------------------- session: subpackages
SESSION = {
    "archive": [
        ("archive", "store"),
        ("archive_binding", "binding"),
        ("archive_index", "index"),
        ("archive_io", "io"),
        ("archive_manifest", "manifest"),
        ("archive_mirror", "mirror"),
        ("archive_volumes", "volumes"),
        ("event_journal", "journal"),
        ("page_ranges", "page_ranges"),
    ],
    "checkpoint": [
        ("checkpoint_codec", "codec"),
        ("checkpoint_index", "index"),
        ("checkpoint_repair", "repair"),
        ("checkpoint_writer", "writer"),
    ],
    "storage": [
        ("storage_meter", "meter"),
        ("storage_policy", "policy"),
        ("storage_reclaim", "reclaim"),
    ],
    "summary": [
        ("summary_commands", "commands"),
        ("summary_commit", "commit"),
        ("summary_source", "source"),
    ],
    "turn": [
        ("turn", "record"),
        ("turn_execution", "execution"),
        ("turn_flow", "flow"),
        ("turn_lifetime", "lifetime"),
        ("attempt_record", "attempt"),
        ("execution_slot", "slot"),
        ("run_control", "control"),
        ("preparation", "preparation"),
        ("masking", "masking"),
    ],
    "input": [
        ("delivery", "delivery"),
        ("submission", "submission"),
        ("outbox", "outbox"),
        ("steering", "steering"),
        ("messages", "messages"),
        ("input_receipt", "receipt"),
    ],
    "binding": [
        ("registry", "registry"),
        ("live", "live"),
        ("replacement", "replacement"),
        ("saved_execution", "saved"),
        ("lifetime", "lifetime"),
        ("owned_sessions", "owned"),
        ("switch_intent", "switch_intent"),
        ("native_handoff", "native_handoff"),
        ("identity", "identity"),
        ("engines", "engines"),
    ],
    "record": [
        ("store", "store"),
        ("record", "saved"),
        ("replay", "replay"),
        ("import_target", "import_target"),
        ("indexed_store", "indexed"),
        ("output_store", "output"),
        ("conversation_history", "history"),
    ],
    "meter": [("context", "context"), ("token_count", "token_count"), ("speed", "speed")],
    "view": [("transcript", "transcript"), ("events", "events"), ("observe", "observe")],
    "goal": [("goal", "goal"), ("goal_execution", "execution")],
    "recall": [("recall", "recall"), ("recall_budget", "budget")],
}
for sub, pairs in SESSION.items():
    new(f"{S}/{sub}/__init__.py", f"Session {sub} 子包。")
    for src, dst in pairs:
        move(f"{S}/{src}.py", f"{S}/{sub}/{dst}.py")
move(
    f"{S}/model_engine.py",
    f"{S}/harness_engine.py",
    "这是 WittyHarness 自有引擎，不是“ChatGPT Plan 引擎”。",
)

# ---------------------------------------------------------------- desktop/ui: host and service split
for name in [
    "main",
    "preload",
    "entry",
    "commands",
    "serviceClient",
    "nativeActions",
    "videoProtocol",
    "webPreview",
    "windowBounds",
    "buildinfo",
]:
    move(f"{U}/{name}.ts", f"{U}/host/{name}.ts")
UI = {
    "service": [
        ("service", "service"),
        ("service_entry", "entry"),
        ("service_lifetime", "lifetime"),
        ("command_bridge", "command_bridge"),
        ("page_wiring", "page_wiring"),
        ("session_owners", "session_owners"),
        ("memory_wiring", "memory_wiring"),
        ("platform", "platform"),
        ("electron_platform", "electron_platform"),
        ("errors", "errors"),
    ],
    "session": [
        ("browse_session", "browse"),
        ("composer", "composer"),
        ("session_controls", "controls"),
        ("session_events", "events"),
        ("session_presentation", "presentation"),
        ("session_rows", "rows"),
        ("session_tabs", "tabs"),
        ("tab_release", "tab_release"),
    ],
    "history": [
        ("history_pages", "pages"),
        ("history_panel", "panel"),
        ("history_projection", "projection"),
        ("expert_history", "expert_history"),
        ("expert_roster", "expert_roster"),
    ],
    "page": [
        ("page_bootstrap", "bootstrap"),
        ("page_updates", "updates"),
        ("turn_delta", "turn_delta"),
        ("turn_projection", "turn_projection"),
        ("turn_window", "turn_window"),
        ("viewmodel", "viewmodel"),
        ("cache", "cache"),
        ("display_cache", "display_cache"),
        ("toolinfo", "toolinfo"),
        ("timefmt", "timefmt"),
    ],
    "sidebar": [("sidebar_listings", "listings"), ("sidebar_order", "order")],
    "media": [
        ("audio", "audio"),
        ("sounds", "sounds"),
        ("pictures", "pictures"),
        ("documents", "documents"),
        ("inline_svg", "inline_svg"),
        ("video_files", "video_files"),
        ("file_panel", "file_panel"),
        ("files", "files"),
    ],
    "panel": [
        ("import_panel", "import_panel"),
        ("memory_panel", "memory_panel"),
        ("memory_view", "memory_view"),
        ("project_panel", "project_panel"),
    ],
}
for sub, pairs in UI.items():
    new(f"{U}/{sub}/__init__.py", f"desktop/ui {sub} 子包。")
    for src, dst in pairs:
        move(f"{U}/{src}.py", f"{U}/{sub}/{dst}.py")

# ---------------------------------------------------------------- tests and checks
new(
    "tests/architecture/test_layers.py",
    "分层规则 L1–L6：禁止的 import 方向、包内循环、跨包私有属性访问。",
)
new(
    "tests/architecture/test_residue.py",
    "残留检查：本清单的旧路径不存在，仓库和安装包里搜不到旧模块路径与旧类名。",
)
new(
    "tests/architecture/test_naming.py",
    "命名合规：每个后端包有规定的文件和类，并实现 contracts 的 Protocol。",
)
new(
    "tests/provider/test_contracts.py",
    "同一套契约用例参数化跑遍 chatgpt、api、grok、devin、factory、antigravity。",
)
new(
    "tests/persistence/test_symmetry.py",
    "持久化读写对称：经真实写入接口生成所有可写状态，必须能读回并往返一致；读写共用同一取值定义。",
)
new(
    "tests/provider/test_acp_guarded_prompt.py",
    "受控席指令去重（F16）：假 ACP 进程记录每次 session/prompt；第二轮不含未变的指令段与工具索引；改一处 AGENTS.md 只补该段；session/load 恢复不重发；新会话重发整份；Factory 受控席两轮只起一次进程。",
)
new(
    "tests/provider/test_steering.py",
    "引导契约：外部循环后端按 initialize 声明打开引导；回合中途的 prompt 并入同一回合；被拒时文字放回输入框；回合刚结束时按普通消息发出；不支持时界面不提供引导。",
)
new(
    "tests/fusion/test_interrupt_evidence.py",
    "异常退出：冻结计划与 V1.2 工单各自在进程级重开后按证据推进或如实失败，不重发、不卡在 409。",
)
new(
    "tests/fusion/test_budget_handoff.py",
    "预算续派：步数、时间、Token 三种暂停；打断后收尾、四种协议的强制工具、600 秒到期回退，兜底收尾不计入预算；每轮额度不扣累计用量；固定格式返回的校验与回退；旧上限字段的兼容读取；Main 重算后自动派回同一 task id 的同一专家和会话；默认续到完成，用户上限（核对原话来源）到了就停；刹车时不续派；原生席位经 ACP 续派。",
)
new(
    "tests/fusion/test_observer_wiring.py",
    "Observer 接入：自有循环与原生席位的重复调用被暂停；开关关闭不暂停；判定关闭不发模型请求；被报告的工单不自动续派。",
)
new(
    "tests/architecture/test_backend_registry.py",
    "后端注册表单一来源：注册表以外不再出现后端 id 的字面量清单（行前缀、显示名、引擎列表）。",
)
new(
    "tests/fusion/test_detail_protocol.py",
    "取证协议（F6）：代码围栏、截断 JSON、坏回复后同次纠错并保留已读证据、供应商异常、点开头与无后缀文件、tree 与 search_under 的清单复用和截断续查、受保护路径不出现、完整覆盖下的否定结论与不完整覆盖仍记未决、伪引用不能通过。",
)
new(
    "tests/fusion/test_permission_passthrough.py",
    "权限透传（F12）：专家、~runner、~qs 与原生席位按 Main 当前档位裁决；full 下 shell 可跑测试与写入，task 路径外的写入只记录不拦截；ask 档出现审批卡且等待不计入单轮时间；proceed_always 不跨专家；切档立即生效；问答／计划意图与 Plan 模式不提权。",
)
new(
    "tests/fusion/test_identity_affinity.py",
    "身份亲和（F13）：未配置等价；身份相符优先；同身份按 AA Index 决胜；QS 四步顺序与转 L1／L3；作者不自审；专属锁定不跨身份兜底；用户新增身份可选可命中；身份删除按无亲和；detail_seat 优先 Researcher；Policy 读写对称与 0.4.0 兼容。",
)
new(
    "tests/persistence/test_job_store_schema.py",
    "工单库结构迁移（§8.1）：空库建到当前阶段版本；0.4.0 结构的库迁移后旧表行不变；迁移失败回滚；更高版本照常读写；0.4.0 读写代码在新库上照常工作，新版读回 0.4.0 后写入的任务取默认值。",
)
new("tests/error/test_codes.py", "错误码定义、文档同步、返回结构、每个原因码在所有语种都有文案。")
new("tests/error/test_log.py", "错误日志：文件名与换块、5 MB 上限、保留 7 天、并发追加、脱敏。")
new(
    "tests/catalog.json", "完整测试用例库：每个需求编号对应的用例；check_ci.py 校验没有需求缺用例。"
)
