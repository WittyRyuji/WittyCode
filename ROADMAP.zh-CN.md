# Roadmap

[English](ROADMAP.md) | 简体中文

WittyCode 接下来打算做的事，大致按优先级排列。不写日期：做好了才算，顺序也可能调整。做完的事从这里移到发布说明。

## 现在

- **六个来源的兼容性**：分别验证 WittyHarness 的 ChatGPT Plan、API Provider、Grok 订阅，以及通过 ACP 接入的 Devin、Factory 和 Antigravity。按版本记录窗口、用量、引导、撤回和恢复的实测结果；不把一个 CLI 的能力套给另一个。
- **版本兼容**：在新旧 Windows 安装包之间核对设置、会话和 Fusion 工单。记录旧版回存时不能保留的新字段。
- **保持 CI 全绿**：每次推送和 PR 跑单元测试和页面检查；整机测试和变异测试留在本地。

## 下一步

- **扩展独立性**：逐步减少对外部技能设置的依赖，保留只读导入和显式配置。
- **无人值守时更安全的默认值**：`/goal` 和长循环的默认更保守，「完全访问」前的提醒更明确。
- **代码签名**：项目满足条件后，申请面向开源项目的免费代码签名（例如 SignPath Foundation）；在那之前发布包不签名。
- **自动更新**：检查新版本并就地更新，按发布的校验和核对。
- **包管理器**：winget 和 Scoop 清单。
- **中英文界面**：补齐文案和错误详情，检查切换语言后的对话、设置和预览。

## 以后

- **Fusion 长任务**：用多轮工单验证专家交接、检查结果、暂停和恢复，覆盖不同来源组合。
- **Bedrock 真机**：在真实账号上跑通一次完整请求（请求签名已与 botocore 核对过）。
- **代理循环审阅的后续项**（`docs/` 里循环审阅的 L2–L12）。
- **更多引擎支持运行中提问**（引擎本身支持时）。
- **技能和插件的安全检查**：在它们的指令交给模型之前。

## 暂不计划

- macOS 和 Linux：应用、测试和发布包目前都只针对 Windows。

想法和需求欢迎在 [Discussions](https://github.com/WittyRyuji/WittyCode/discussions) 提，bug 请提到 [Issues](https://github.com/WittyRyuji/WittyCode/issues)。
