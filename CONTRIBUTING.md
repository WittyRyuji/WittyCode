# Contributing

Thanks for your interest in WittyCode.

## Issues and ideas

- Bugs: open an [issue](https://github.com/WittyRyuji/WittyCode/issues) with the version, what you did, what you expected
  and what happened. Leave out personal data (paths with your user name, keys, account details).
- Ideas and questions: [Discussions](https://github.com/WittyRyuji/WittyCode/discussions).
- Security problems: see [SECURITY.md](SECURITY.md), not a public issue.

## Pull requests

**Every outside pull request is reviewed and audited by the maintainer before anything is merged, and not every pull request
will be merged.** WittyCode runs commands on users' computers, so changes are read line by line, and a change can be declined
when it does not fit the project's direction, adds a dependency, or cannot be checked. For anything larger than a small fix,
please open an issue or a discussion first so the approach can be agreed on before you spend time on it.

Workflows of a pull request from a fork run only after the maintainer approves them.

What a pull request needs:

- **Python and TypeScript.** The React renderer is in `desktop/frontend/`, the Electron host in `desktop/ui/host/` and the Python bridge in `desktop/ui/service/`. Follow the [source build instructions](README.md#get-started) from the repository root.
- **Tests for every change**, and the whole suite green:

  ```powershell
  .\.venv\Scripts\python.exe scripts/check_ci.py --clean
  .\.venv\Scripts\python.exe scripts/check_ci.py --clean --part windows
  ```

  These commands manage their own test runs. The first covers CI; the second builds and exercises the Windows app. Run them separately. When adding tests, refresh `tests/catalog.json` with `dev-tool/architecture/catalog.py --refresh` and link the cases to their requirements.
  For UI changes, inspect the rebuilt app and include a screenshot with synthetic data where useful.
- **No new dependency without a reason** given in the pull request; versions are pinned in `constraints.txt` /
  `package-lock.json`, and a version published less than a week ago is not taken.
- **Nothing private in the repository**: no real paths or user names, keys or tokens, e-mail addresses, account or session
  ids. Tests and examples use neutral names (`demo@example.com`, `C:\Users\me\…`).
- **Keep providers separate.** Put source-specific code under `core/provider/` and share wire protocols through `common/` or `acp/`. WittyHarness does not require the external agents. Session and desktop code access Fusion through its public facade.
- Commit titles in English, one imperative line; the body says what and why.

By contributing you agree that your contribution is licensed under the project's [Apache License 2.0](LICENSE).
