# WittyCode 前端

React 19 + TypeScript + Vite。同一个页面有两种运行方式，打开时（第一次渲染之前，`src/mode.ts`）决定：

- **正式界面（live）**：在 WittyCode 的 Electron 窗口里（preload 提供 `window.wittycode`，URL 带 `?live=1` 时也进入正式模式）。桌面服务由 `desktop/assembly.py` 装配，Python 服务入口是 `desktop/ui/service/entry.py`，每个动作是一次对 Python 的调用（`src/live.ts`），Python 的事件改页面的状态（`page/reducer.ts`）。`app.init` 回答之前只画标题栏，没有任何演示数据，也没有审阅栏。
- **设计审阅（mock）**：在普通浏览器里打开。真实的 React 组件 + 模拟数据（`src/mock/`）。

## 看效果

- 单文件版（不用服务器、不用网络，双击即可）：`npm run build` 后的 `dist/index.html`，已复制一份到 `../../outputs/wittycode-design-review.html`。
- 开发：`npm run dev`，浏览器打开提示的地址。
- 页面顶部的黑色「设计审阅」栏只在原型里有：切换主题、窗口宽度、跳到各个场景、看设计规范。点「隐藏」可以去掉它和模拟的窗口外框。
- 用 URL 参数固定场景，例如 `?scene=approve&theme=dark&expand=all`。`scene` 可选 `done|long|live|approve|ask|dead|empty|none|index|chatgpt|devin|api`；`switch=devin|chatgpt|back` 演示切换模型，`back` 先换到 Devin 再切回 ChatGPT。其他参数见 `src/lib/params.ts`。
- 用 `settings=providers` 打开账号与模型页：`chatgpt=signed-out|signing-in|no-plan|unwelcomed`、`devin=signed-out|signing-in|missing`、`providers=none`（没有 API Provider）、`provider=<id>` 或 `provider=new:<预设>`（直接打开编辑器）。

## 和 Python 的接口（正式界面）

Electron preload 暴露有限的 `window.wittycode.commands` 和 `onEvent`。主进程验证调用参数，再用私有 stdio 向 Python 服务转发带编号的帧；原生窗口命令在主进程完成。错误由 Promise 返回，事件由 `onEvent` 推送。调用和事件的类型在 `protocol.ts`；传输、超时和断线处理在 `src/transport.ts`。

- 调用：`app.init`、`project.*`、`session.*`（新建、打开已保存的、关闭、停止、重连、发送、回答批准和提问、`choose` 改模型 / 推理 / 权限 / 模式，没有 id 时改新会话的默认值）、`attachments.*`（附件由 Python 收下、压缩、保存；页面把拖入 / 粘贴的文件读成 base64 交给它，超过 64 MiB 的不读；📎 用 Python 的文件对话框）、`settings.set`、`factory.*`、`antigravity.*`、`chatgpt.*`、`grok.*`、`devin.*`、`providers.*`、`window.*`、`files.*`（助手文字里点到的文件：`files.read` 给右侧栏的文本，`files.open` 的 `how` = `default` / `choose` / `reveal`，`files.resolve` 给复制路径；相对路径按会话的项目文件夹找，程序和脚本不会因默认打开而运行）、`shell.openExternal`（页面里的链接只交给系统浏览器，只认 http / https / mailto，页面自己从不跳转）。
- 事件：`notice`、`tabs`、`sidebar`、`models`、`defaults`、`session`、`turns`、`restore`、`settings`、`accounts`、`window`、`closeRequested`。
- id：打开的会话用页面标签 id；历史行前缀来自 `core/provider/sources.py`。自有循环共用 `cg:`，原生会话分别用 `dv:`、`fy:`、`ag:`。轮次与块的展开状态按会话区分。
- 时间：Python 给 `modifiedAt`（毫秒），「刚刚 / 5 分钟前 / 昨天 14:20」由页面自己写（`src/lib/time.ts`，与 `timefmt.py` 一致），每 30 秒刷新。
- 窗口：页面画标题栏，Electron 用 CSS 拖动区域和原生边框命中处理移动、缩放；快捷键 Ctrl+N / W / O / L / End / B / , / Q、F5、Esc 在正式界面里都有效。

## 账号与模型

下面是 `bridge.ts` 里的那部分（组件直接用），原型里由 `src/mock/bridge.ts` 假装回答，正式界面里是 `src/liveBridge.ts`：

| 调用 | 作用 |
| --- | --- |
| `factory.account` / `factory.configure`、`antigravity.account` / `antigravity.configure` | 原生 CLI 探测、路径与启用状态，账号由外部管理；见 `protocol.ts` |
| `chatgpt.account()` / `login()` / `cancelLogin()` / `logout()` / `use()` | ChatGPT Plan：浏览器登录、取消、退出或切换账号 |
| `grok.account()` / `login()` / `reopen()` / `cancelLogin()` / `logout()` | Grok 订阅：查看状态、发起或重新打开登录、取消、退出 |
| `devin.account()` / `login()` / `cancelLogin()` / `logout()` / `setEnabled(on)` | 由 Devin CLI 管理授权；不读取或复制其令牌 |
| `providers.save(draft)` / `remove(id)` | API Provider 写进 / 删出 WittyCode 自己的 `models.json`（`customModels`）。默认推荐**环境变量**：编辑器填变量名，配置写 `${变量名}`。「直接输入（不推荐）」只保存绑定当前 Windows 用户、接口类型和 Base URL 的 DPAPI 密文，不回填；留空保留，改端点需重新输入。直接输入不能与高级设置中的自定义 `Authorization` 或 API Key 请求头并用。旧明文仅为兼容保留，改用其他来源并保存后从模型配置移除。 |
| `providers.test(draft)` / `listModels(draft)` | 测试连接（耗时、模型数、失败原因）；向服务端要模型 ID 列表。可使用当前输入但尚未保存的密钥，不写入配置。 |
| `providers.envStatus(names)` | 每个变量名的状态：`set`（当前进程可读取）、`pending`（已写进用户环境变量，但 WittyCode 启动在先，需重启）、`unset`（没有）。没设置时界面给出可复制的 `setx` 命令 |
| `window.minimize()` / `toggleMaximize()` / `close()` / `isMaximized()` | **标题栏由页面自绘**。Electron 主进程处理这些命令，Windows 保留原生贴边和分屏。 |

按 `app.init` 返回的 `backendRegistry` 区分模型来源与运行引擎。ChatGPT Plan、API Provider 和 Grok 订阅由 WittyHarness 运行；Devin、Factory 和 Antigravity 使用各自的 ACP 会话。Codex 是历史导入来源，不是当前运行引擎。

跨引擎切换保留当前标签。交接界面见 `src/lib/handoff.ts`、`src/lib/carry.ts`，后端绑定和切换状态见 `core/session/binding/`。切换模型不等于退出原账号。

## 命令

| 命令 | 作用 |
| --- | --- |
| `npm run build` | 只打包成单个 `dist/index.html`，不做检查（脚本、样式、字体、图片全部内联；带 Content-Security-Policy，只允许内联脚本、样式和 `data:` 图片、字体，不许任何网络） |
| `npm run build:app` | 同上，再确认它不引用任何外部文件、CSP 在所有脚本和样式之前（`build/selfcontained.mjs`），然后复制到 `../ui_dist/index.html`（WittyCode 加载的就是它） |
| `npm run check` | 构建前的静态检查：类型检查（`npm run typecheck`）加单元测试（`npm run unit`） |
| `npm run check:page` | 构建后的页面检查：就绪检查、`check/check.mjs` 和 `check/check-live.mjs`（需先 `npm run build` 和 `desktop/ui` 的 Electron） |
| `npm run typecheck` | 只做类型检查 |
| `node check/unit.mjs`（`npm run unit`） | `page/reducer.ts` 和 `src/lib/` 纯逻辑的单元测试（含公式分隔符归一化 `markdownMath.ts`），Node 直接跑 .ts，不用装别的 |
| `node check/check.mjs` | 设计审阅页：用真实鼠标键盘事件（锁定的 Electron + CDP 驱动 `check/cdp.mjs`）检查交互（含账号登录、API Provider 增删改测、环境变量状态、自绘标题栏、模型菜单分组、同对话换引擎、单文件和 CSP），需先 `npm run build` |
| `node check/check-live.mjs` | 正式界面：用真实 Electron 渲染器和模拟 preload 检查标签、流式文字、审批、提问、附件、换引擎、快捷键、设置和关闭询问。生产 preload 与私有 stdio 由整机套件覆盖。 |
| `node check/shots.mjs [过滤词]` | 设计审阅页深色 / 浅色各 42 张截图，输出到 `shots/` |

## 结构

| 位置 | 作用 |
| --- | --- |
| `src/styles/tokens.css` | **设计变量**：颜色、字号、线宽、形状。组件只用变量，深色主题只是换一组值 |
| `src/styles/fonts.css` | 字体：Inter（界面和正文）、JetBrains Mono（代码、路径、数字），woff2 随程序打包；中文用系统的微软雅黑 UI |
| `types.ts` | 界面渲染的数据结构，对应 `desktop/ui/page/viewmodel.py` 的 JSON；也含引擎、模型来源、账号、API Provider |
| `src/mode.ts` | 正式界面还是设计审阅：第一次渲染之前决定 |
| `protocol.ts`、`src/transport.ts` | 调用、事件的类型及 Electron preload 传输 |
| `src/live.ts`、`page/reducer.ts`、`src/liveBridge.ts` | 正式界面的动作（调用 Python）；事件怎样改状态（纯函数，有单元测试）；组件用的 Bridge |
| `bridge.ts`、`src/bridge-instance.ts` | 账号、Provider、窗口这部分接口，和按模式选出的实现 |
| `src/store.ts` | 全部状态和动作（zustand）。这里的动作是设计审阅的；正式界面启动时换成 `live.ts` 里的 |
| `src/lib/vocab.ts` | 推理档位、权限档位、模式、接口类型、Provider 预设的用词（两种模式共用） |
| `src/mock/` | 模拟数据和模拟 Droid（`simulator.ts`：发消息后流式回答、申请批准；`attachments.ts`：在页面里读附件） |
| `src/components/` | TitleBar（自绘标题栏）、InspectorSplitter（右栏宽度）、Sidebar、Tabs、Transcript（`blocks/`）、Composer、StatusBar、Settings、ProvidersPage、ProviderEditor、Overlays、Brand |
| `src/components/blocks/MathFormula.tsx`、`src/lib/markdownMath.ts`、`src/styles/math.css` | 聊天公式：`$…$`、`$$…$$`、`\(…\)`、`\[…\]` 四种分隔符。归一化把后两种转成 `$`/`$$`（跳过代码、链接目标、保住货币；独占一行的 `$$…$$`/`\[…\]` 变成整行排版），`remark-math` 分词后交给 KaTeX 的 MathML 输出，Electron Chromium 原生排版、不打包字体；坏或写了一半的公式原地显示源码 |
| `build/` | 只管构建：`copy-app.mjs` 和 `selfcontained.mjs`（`build:app` 的复制和自包含确认）、`extract-brand.mjs`、`generate_dragon_nest.py`（生成素材） |
| `check/` | 只管检查：`unit.mjs` 和各 `*.test.mjs`、页面检查 `check*.mjs`（`cdp.mjs` 驱动、`fake-backend.mjs` 模拟后端）、截图与预览（`shots.mjs`、`readme-shots.mjs`、`*-preview.mjs`） |
| `src/assets/brand/` | 方形图标（`icon-256.png`）和从「WITTY LOONG 白色LOGO.svg」抽出的龙头、字标路径 |

## 设计依据

界面从 WITTY LOONG 的两个 Logo 推出来：纯黑白、粗线条、直角、方框、反白字牌。没有强调色，「强调」就是墨色本身；只有表达含义的颜色（会话状态、成功 / 警告 / 错误、diff）。细节见页面里的「设计规范」。
