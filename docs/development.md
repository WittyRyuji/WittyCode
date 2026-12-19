# 开发命令与环境

代理的硬约束在 `AGENTS.md`；项目概况和模块图在 `docs/project.md`；事实、决定和坑在 `docs/knowledge.md`。修改存档或工单库前，先查[持久化读写配对与回归入口](persistence-pairs.md)。

## 命令

- 本地与 CI 验收使用 Python 3.11.9、Node 24.22.3。以下命令从仓库根执行，`python` 指 `.\.venv\Scripts\python.exe`。`desktop/_pyguard.py` 检查 3.11 大小版本；`scripts/check_ci.py` 还检查 Python 补丁版本，构建界面时检查 Node 版本。
- **完整验收要分两次**：以下入口各自托管，不要嵌套 `core/test_runs.py`。`--clean` 建独立副本和 Git 根；Python 与 Windows 分组使用临时 venv，涉及界面时用 `npm ci`。每次结果和清理状态见 `outputs/test-runs/<本次运行>/result.json`。

  ```powershell
  .\.venv\Scripts\python.exe scripts/check_ci.py --clean --part all
  .\.venv\Scripts\python.exe scripts/check_ci.py --clean --part windows
  ```

  `all` 合并 `frontend` 与 `python`，不包含 Windows 整机用例。`windows` 重建页面和宿主，收集 `tests/test_app*e2e*.py` 与 `WINDOW_TESTS`，包含进程重开、断连日志和文件链接。
- **格式与静态检查**：`ruff check .` 和 `ruff format --check .`（行宽 100，配置在 `pyproject.toml`），`check_ci.py --part python` 先跑这两项，只检查不改文件。推送前检查：每个克隆执行一次 `git config core.hooksPath .githooks`，`.githooks/pre-push` 会跑同样两项；要改格式时手动运行 `.\.venv\Scripts\python.exe -m ruff format .`。`evals/tasks/` 是题目数据，按源文件校验字节，不参与格式化。
- **Python 分组**：`.\.venv\Scripts\python.exe scripts/check_ci.py --clean --part python`，依次做 Ruff、`dev-tool/architecture/checks.py`、`dev-tool/architecture/catalog.py` 和非整机 pytest。新增用例后用托管运行器执行 `python dev-tool/architecture/catalog.py --refresh` 刷新 `tests/catalog.json` 的清单；关联需求和证据需另行核对，最终验收另跑 `--complete`。
- **定向测试**：`python core/test_runs.py -- python -m pytest tests/test_ci_entry.py -n 0 -q -p no:cacheprovider`。直接托管 `python -m pytest` 默认 `-n 16`，可指定 `-n 8` 或 `-n 0`。临时文件放 `WITTYCODE_TEST_WORK`，只将选定证据写到 `WITTYCODE_TEST_EVIDENCE`。不要跨运行复用或清理工作目录。尚未定位的测试失败见[已知问题](known-issues.md)。
- 构建页面（改 `desktop/frontend/` 后必须做，否则应用和 e2e 跑的是旧页面）：`cd desktop/frontend; npm run build:app`。构建只构建；检查另跑：`npm run check`（类型检查 + 单元测试），页面检查在 `check/`（构建工具在 `build/`）。`scripts/check_ci.py --part frontend` 构建锁定版本的 Electron，再运行 `check-page-readiness.mjs`、`check.mjs`（设计页）和 `check-live.mjs`（真实 Electron 渲染器、模拟 preload）。这组前端检查不依赖 Qt、不调用真实模型；私有管道和生产 preload 另由 Electron 整机用例覆盖。前端还可单独运行 `npm run unit` 和 `npm run typecheck`。
- **源码启动**：按[README 的源码构建步骤](../README.zh-CN.md)准备依赖。在 `desktop/frontend/` 运行 `npm ci`、`npm run build:app`；切到同级的 `desktop/ui/` 运行 `npm ci`、`node node_modules/electron/install.js`、`npm run build`。回到仓库根运行 `.\.venv\Scripts\python.exe -m desktop`；无控制台用 `.\.venv\Scripts\pythonw.exe WittyCode.pyw`。`--debug` 输出后台日志；`--preview` 打开不带应用桥的设计预览。
- 自己开窗口试用时把设置指到 `sandbox/`：`.\.venv\Scripts\python.exe -m desktop --settings sandbox/try/settings.json --project .`（不动 `%APPDATA%\WittyCode\`）。
- 发布包预检：在托管运行中执行 `python scripts/smoke_release.py <发布目录>`。核对打包路径和残留，使用包内 Python 验证 PDF／图片预览、私有管道 `app.init` 和正常退出；不用 Qt，也不代替安装后的 G9。
- 真实窗口冒烟包含在 `scripts/check_ci.py --clean --part windows`：检查原生窗口状态、图标和关闭；不调用真实模型，不使用系统剪贴板。
- README 截图重拍（演示数据，不含真实对话）：`cd desktop/frontend; npm run build; node check/readme-shots.mjs`
- 发布候选：在 `desktop/frontend/` 执行 `npm ci` 和 `npm run build:app`；在 `desktop/ui/` 执行 `npm ci`、`node node_modules/electron/install.js` 和 `npm run build`。回到仓库根运行 `.\.venv\Scripts\python.exe scripts\build_release.py`（`--no-smoke` / `--no-zip` / `--keep-work`）。产物在 `dist/`，包结构见 [项目概况](project.md)。安装及窗口验收都用隔离的合成数据根；安装器 `--install-only` 只安装，不启动 Electron。
- **Antigravity ACP 握手**：安装 agy 后设 `WITTYCODE_AGY_ACP_E2E=1`，运行 `python core/test_runs.py -- python -m pytest tests/provider/test_antigravity_acp.py -k installed_antigravity -n 0 -q -rs -p no:cacheprovider`。普通与受控进程分别使用隔离目录，记录声明的能力与进程回收结果，不发模型提示。实测 agy 1.5.28 的两种握手中，`agentCapabilities._meta.antigravity` 都只有 `tier`、`systemPrompt` 和 `autoReview`，1.5.31 增加 `turnUsage`，两版都没有声明回合中途引导。Antigravity 的引导按官方 ACP 文档打开（`Source.steer_documented`），不看 `initialize`；2026-12-19 真实回合核对：运行中再发一个 `session/prompt` 并入当前回合，先发的 prompt 立即以 `end_turn` 应答且不带用量，回合结束、整回合 `usage` 和停止原因（含 `cancelled`）在后一个应答上。假进程按这个顺序应答，只能防回归，不能代替真实回合。
- **Factory ACP 实测**：安装 Droid 后设 `WITTYCODE_FACTORY_ACP_E2E=1`，运行 `python core/test_runs.py -- python -m pytest tests/provider/test_factory_acp.py -k installed_factory -n 0 -q -rs -p no:cacheprovider`。测试用独立 HOME、合成会话和 `--no-cloud-sync`，不发模型提示。未登录检查列表、受控席启动与 `--list-tools` 的 `currentlyAllowed`。Droid 1.31.0 的 `--only-tools Read,Grep` 仍列出 Script 和 WaitForScript，这不是回合中的许可证明。
- **复用已登录的 Droid，只核对元数据**：获授权后单独设 `WITTYCODE_FACTORY_LOCAL_LOGIN_E2E=1`，上述命令改用 `-k login_metadata`。普通和受控进程各自只请求 `initialize`、`auth/status` 和 `_factory/models/list`，核对登录状态和可用模型集合。登录由 CLI 管理，不传测试密钥、不列会话、不发提示。这不验证真实回合的权限、用量或引导。
- **隔离会话授权实测**：获授权后，上述命令改用 `-k installed_factory_authorized`，按登录方式选一个开关。复用 CLI 登录时设 `WITTYCODE_FACTORY_LOCAL_REPLAY_E2E=1`。测试先在空 HOME 验证同一个 Droid 能从 `FACTORY_SESSIONS_HOME` 指定的目录列出合成档，再用另一份空会话目录复用登录。该变量指向 `.factory/sessions` 的上级主目录；实测 1.35.0 支持，1.31.0 忽略。使用专用测试密钥时，通过环境提供 `FACTORY_API_KEY` 并设 `WITTYCODE_FACTORY_ACP_AUTH_E2E=1`。两路均关闭云同步，只验证合成会话列表、模型目录、加载回放、关闭、无回放恢复、分叉后两份历史及落盘，不发模型提示。跳过不代表验证通过。
- 实机探针用便宜的模型，轮数按任务给的上限。
- **评测集**（`evals/`：衡量自有循环的任务通过率、Token 和用时；设计和读法见 `docs/knowledge.md`「Harness 评测集」）：
  - 不调用模型：`.\.venv\Scripts\python.exe -m evals list`（任务和套件）、`-m evals verify`（每个任务原样必须不通过、套上参考解必须通过）、`-m evals compare <运行 A> <运行 B>`（两次运行逐任务对比）。
  - **调用真实模型**：`.\.venv\Scripts\python.exe -m evals run --model <模型> [--reasoning low] [--suite smoke|core|full]`。默认套件 `core`（10 个任务）；默认预算 100 万 token（`--budget 1m`，最多 `5m`，再大直接拒绝），单任务默认 20 万（`--task-budget`）、30 步、900 秒。结果在 `sandbox/eval/runs/<时间>-<模型>/`：`result.json`、`summary.md`、`transcripts/`（每个任务的对话）、`work/`（任务文件夹）。第一次先用 `--suite smoke`（3 个任务）。
  - 套餐模型需要一份登录。默认用评测自己的资料夹：先运行 `.\.venv\Scripts\python.exe -m desktop --settings sandbox/eval/profile/settings.json`，在窗口里登录一次再关掉；也可以用 `--account <含登录的 chatgpt 文件夹>` 指到别处。API 模型用 `--model api:<provider>:<id> --models <models.json>`，密钥按该文件里的 `${变量名}` 从环境读。
  - 评测没有沙箱：批准的命令以当前用户在本机运行，所以只放不需要外部东西的小任务；任务文件夹之外的读写请求一律拒绝。
  - 改了 `evals/` 之后跑变异检查：`.\.venv\Scripts\python.exe sandbox\mutate_evals.py`（在临时副本里跑，约 25 分钟；`--check` 只查模式串）。

## 关于页联系方式

- 本机构建前，可在 Git 已忽略的 `desktop/frontend/.env.local` 中设置 `VITE_WITTYCODE_CONTACT_EMAIL=demo@example.com`，保留文件中的其他配置。修改后要重新运行 `npm run build:app`；未配置或配置不符合单个邮箱格式时，「联系方式」指向项目的 GitHub Issues。
- GitHub 发布由维护者在仓库 **Settings → Secrets and variables → Actions → Variables** 中设置 `WITTYCODE_CONTACT_EMAIL`。Release 工作流将它映射为 `VITE_WITTYCODE_CONTACT_EMAIL`，注入执行 `scripts/check_ci.py --part all` 的步骤；该步骤构建随后打包的页面。变量未设置时，发布版一样可用 GitHub Issues 联系。邮箱会写进前端发布产物，只填愿意公开的地址；不要把真实地址放进 Git、示例或测试证据。
- 定向验证（仓库根目录，使用项目 venv 的 Python）：`python core/test_runs.py -- node --test desktop/frontend/check/about.test.mjs`。整机验证先设 `$env:WITTYCODE_ABOUT_E2E='1'`，再运行 `python core/test_runs.py -- python -m pytest tests/test_about.py -n 0 -q -p no:cacheprovider`；它在临时目录分别构建空配置和示例配置，不读取本机的 `.env.local`，也不覆盖 `desktop/ui_dist`。

## 测试的坑

- Windows 上用托管入口 `core/test_runs.py` 或 `scripts/check_ci.py` 跑窗口检查。它们从独立的 Win32 桌面启动测试进程树，不切换输入桌面；窗口可以正常显示、接收 CDP 输入和截图，但不出现在用户屏幕上。不要直接运行会显示窗口的 Electron 测试脚本。创建测试桌面失败时停止，不退回用户桌面。

- 变异脚本 `sandbox/mutate_*.py` 有两种：**在副本里跑**的（`mutate_llm.py`、`mutate_commands.py`、`mutate_harness_g*.py`……，有 `--check`）可以直接跑；**直接改工作树**的老脚本（`mutate_compaction.py`、`mutate_chatgpt.py`、`mutate_curate.py`……）没有 `--check` 保护，`import` 就开跑，被超时杀掉会把变异留在源码里：要跑就完整地跑、不设短超时，最好在仓库的临时副本里跑，跑完用全量 pytest 确认工作树完好。只读地查模式串用 `sandbox/check_old_patterns.py`。细节见 `docs/knowledge.md`「变异脚本两种」。
- 整机用例用 `tests/electron_support.py` 的 `Rig`，等待可观察的页面、模型或窗口状态，不假定服务回执和 React 提交同帧发生。测试剪贴板由 renderer 夹具接管。
- 无 Qt 的源码验收（Windows）：先构建前端和 Electron 宿主，在仓库根目录用托管测试运行器执行 `python -m scripts.check_no_qt`（这里的 `python` 是项目 venv）。它只在本次工作目录创建环境，复制测试所需白名单包，确认没有 Qt 绑定或 qasync，再串行跑 CI 的整机用例；不下载依赖或打开真实账号。
- 聊天公式（`desktop/frontend/src/lib/markdownMath.ts` 的分隔符归一化）改后跑 `cd desktop/frontend; npm run unit`；Electron 排版回归在 `tests/test_app_math_e2e.py`（需构建前端和 Electron 主机，KaTeX 输出的 MathML 由 Chromium 原生绘制），公式截图留在 `WITTYCODE_TEST_EVIDENCE/math-chat.png`。
- 测试**不许碰用户的目录**：`tests/conftest.py` 的 autouse `_no_files_of_the_real_user` 把每个测试的 `WITTYCODE_SETTINGS` 指到临时目录；测默认位置的测试自己再 `monkeypatch` `WITTYCODE_SETTINGS` 和 `Path.home`（见[知识库](knowledge.md)的测试隔离记录）。
- 往工具声明或系统提示里加东西会抬高每个请求的固定 token，按窗口大小调好的压缩测试可能要跟着调（`tests/test_chatgpt_compaction.py` 的 `roomy`）。

## 环境

- Shell 是 Windows PowerShell 5.1：不用 `&&`，用 `;` 和 `$LASTEXITCODE`。
- **不要用 `Get-Content` / `Set-Content` 改带中文的文件**：它们按系统代码页读无 BOM 的 UTF-8，再按 UTF-8 写回，中文全变成乱码。改文件用编辑工具或 Python；`sandbox/scan_mojibake.py` 扫整个仓库，`sandbox/repair_mojibake.py <文件> --write` 能把「UTF-8 被当 Windows-1252 读」的错位还原（可逆）。
- `docs/knowledge.md` 和 `docs/handoff.md` 里有几千字的长行：搜索时只列文件名或限制输出长度。
- 有的代理的 shell 里设置了环境变量 `GIT_SSH_COMMAND`，它会盖过仓库的 `core.sshCommand`：推送前在同一条命令里先重设它（见 `docs/knowledge.md`「斜杠菜单去掉 `/new`…」一条的 (d)）。

## 项目规则

本项目自己的规则，以及 `AGENTS.md` 的规则在这里具体指什么。改代码、开窗口、调用真实模型或提交之前看一遍。

- **语言**：代码只用 Python 和 React（TypeScript）。任何用途都不许引入 C#、C++、Rust 等其他语言，小工具、启动器、安装器也不行；需要的东西用 Python 或前端工具链做。
- **不许改的文件**：`spikes/ctx_long_session.py`、`fixtures/long_session/` 和 `LICENSE`。
- **用户的数据和设置**在 `%APPDATA%\WittyCode\` 和旧位置 `%APPDATA%\droid-desk\`。自己开的窗口用 `--settings` 指到 `sandbox/` 里，并尽快关掉；真实模型调用的工作目录放在 `sandbox/` 下。
- **公开仓库**：下面这些不许进库，截图、录像、测试数据、代码注释、提交说明和文档里都不行——真实路径和用户名、机器信息、令牌和密钥、SSH 密钥文件名、邮箱、账号和会话 id、套餐等级、用户的其他项目和个人内容。演示和测试用中性名字（`demo@example.com`、`C:\Users\me\…`、项目 `wittycode` / `inventory-api`）。测试里的假密钥拆开写（`"sk-" + "…"`），不要绕过密钥扫描。进库前用 `git grep` 自查；更细的清单在 `docs/project.md`「仓库与许可证」。唯一的例外是 Python 文件头的 `Author` 一行：照用户给的文件头格式写作者名和邮箱（2026-12-01 用户确认）；别处仍不许出现邮箱。
- **提交格式**：见下面「Git」一节。

## Git

- 远端 `origin` 是公开仓库。提交标题用英文一行祈使句（如 `Add file links in the conversation`），正文写做了什么和为什么，结尾带上做这次改动的代理的 `Co-authored-by` 行。提交前看一遍 `git status` 和暂存的差异，不要把无关文件带进去。
- `sandbox/` 整个被忽略，只放行文档里要求别人跑的脚本；新脚本如果文档要求别人跑，要在 `.gitignore` 里加放行。`desktop/ui_dist/`、`dist/`、`build/`、`.venv*`、`outputs/` 不进库。`.gitattributes` 是 `* text=auto`（库里统一 LF；「LF will be replaced by CRLF」的提示不是问题）。
