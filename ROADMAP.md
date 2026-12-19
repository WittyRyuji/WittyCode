# Roadmap

English | [简体中文](ROADMAP.zh-CN.md)

What WittyCode plans to do, in rough order of priority. There are no dates: items move when they are ready, and the order can change. Done items leave this page and go into the release notes.

## Now

- **Six-source compatibility**: verify ChatGPT Plan, API providers and Grok subscriptions on WittyHarness, and Devin, Factory and Antigravity over ACP. Track context size, usage, steering, retraction and recovery by version rather than assuming different CLIs share capabilities.
- **Release compatibility**: check settings, conversations and Fusion work orders across Windows builds. Document which new fields an older build drops when saving.
- **CI that stays green**: the unit and page checks on every push and pull request; the whole-window tests and mutation tests stay local.

## Next

- **Extension independence**: reduce reliance on other apps’ skill settings while preserving read-only imports and explicit configuration.
- **Safer defaults for unattended runs**: tighter defaults for `/goal` and long loops, clearer warnings before the `full` level.
- **Code signing**: apply to a free code-signing program for open-source projects (for example SignPath Foundation) once the project meets its requirements; until then releases are unsigned.
- **Automatic updates**: check for a new release and update in place, verified against the published checksum.
- **Package managers**: winget and Scoop manifests.
- **English and Chinese interfaces**: complete message and error translations and check conversations, settings and previews after a language change.

## Later

- **Long-running Fusion tasks**: exercise handoffs, checks, pauses and recovery across multiple rounds and combinations of sources.
- **Bedrock on a real account**: complete a real request end to end (the request signing is already checked against botocore).
- **Agent-loop review follow-ups** (items L2–L12 of the loop review in `docs/`).
- **Asking mid-turn on more engines** where the engine supports it.
- **Skill and plugin safety checks** before their instructions reach a model.

## Not planned for now

- macOS and Linux: the app, its tests and its release are Windows-only for now.

Ideas and requests are welcome in [Discussions](https://github.com/WittyRyuji/WittyCode/discussions); bugs go to [Issues](https://github.com/WittyRyuji/WittyCode/issues).
