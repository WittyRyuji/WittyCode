# --------------------------------------------------------------------------
# Info      :   Check the desktop catalogs: one Markdown file per language, same keys and arguments.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Runs without the window host; temporary catalogs live in tmp_path only.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Release checks and fallback rules of desktop/localization/<locale>.md."""

from __future__ import annotations

import pytest

from desktop.localization import messages
from desktop.localization.messages import (
    BASE,
    CatalogError,
    arguments,
    catalogs,
    language_of,
    message,
    read_catalog,
)

WORK_ORDER_KEYS = (
    "fusion.plan.planning",
    "fusion.plan.replanning",
    "fusion.plan.done",
    "fusion.plan.updating",
    "fusion.task.join",
    "fusion.task.budget.estimating",
    "fusion.task.budget.reestimating",
    "fusion.task.push",
    "fusion.task.resume",
    "fusion.task.get_result",
)


def test_shipped_catalogs_have_the_same_keys_and_arguments():
    tables = catalogs()
    assert {"zh-CN", "en-US"} <= tables.keys()
    for table in tables.values():
        assert table.keys() == tables[BASE].keys()
        assert all(arguments(value) == arguments(tables[BASE][key]) for key, value in table.items())
    assert all(key in tables["zh-CN"] for key in WORK_ORDER_KEYS)


def test_service_language_is_live_for_running_tasks_and_isolated_between_profiles():
    import asyncio

    from desktop.setting.profile import AppSettings
    from desktop.ui.service.errors import AppError, error_payload

    async def scenario():
        profile = AppSettings()
        error = AppError("session.setting.invalid")
        resume = asyncio.Event()

        async def waiting_call():
            await resume.wait()
            return error_payload(error)

        with messages.using_language(profile):
            running = asyncio.create_task(waiting_call())
            with messages.using_language(AppSettings()):
                profile.ui_language = "en-US"
                resume.set()
                assert (await running)["ErrorMsg"] == "Invalid setting value."
                assert str(error) == "这个设置的值不合法。"
            assert str(error) == "Invalid setting value."
            assert await asyncio.to_thread(str, error) == "Invalid setting value."
            assert message("fusion.task.push", language="zh-CN") == "启动任务"
        assert str(error) == "这个设置的值不合法。"

    asyncio.run(scenario())


def test_session_notices_keep_facts_without_a_desktop_and_rerender_nested_arguments():
    from core.error.base import ui_text
    from core.extension.hooks import Hooks, PromptContext, PromptEvent
    from core.session.goal import goal
    from desktop.setting.profile import AppSettings

    notice = goal.step(goal.Goal("task"), goal.Round("GOAL: DONE", True)).notice
    assert notice == "goal.accepted" and notice.values == {"rounds": 1}
    profile = AppSettings()
    with messages.using_language(profile):
        assert messages.current_text(notice) == "目标已验收（用了 1 轮）。"
        hooks = Hooks()
        hooks.on_prompt(
            lambda _: PromptContext("", ui_text("memory.captured", title="raw {title}"))
        )
        hooks.on_prompt(lambda _: PromptContext("model", ui_text("hook.skills", names=("a", "b"))))
        result = hooks.prompt(PromptEvent("devin", "", "input"))
        assert result.text == "model" and result.notice.endswith("已载入技能 a、b")
        profile.ui_language = "en-US"
        assert messages.current_text(notice).startswith("Goal accepted")
        assert messages.current_text(result.notice) == (
            "Remembered “raw {title}”. Edit or forget it under Settings › Shared memory. · Loaded skills: a, b"
        )
    assert ui_text("goal.accepted", rounds=2) == "goal.accepted"


def test_question_language_does_not_change_the_answer_or_rewrite_supplier_choices(desktop_language):
    from core.prompt.elicitation import plan_of, reply_for
    from core.prompt.interaction import QuestionPrompt
    from desktop.ui.page.viewmodel import prompt_json

    plan = plan_of(
        {
            "mode": "form",
            "serverName": "demo",
            "_meta": {
                "codex_approval_kind": "mcp_tool_call",
                "persist": ["session", "always"],
                "tool_params": {"name": "sample"},
            },
        }
    )
    card = QuestionPrompt("q", "call", plan.views)
    zh = prompt_json(card)["questions"][0]
    selected = zh["options"][1]
    assert zh["optionLabels"][1] == "允许，本会话内同一工具不再询问"
    assert "参数：name=sample" in zh["question"]
    desktop_language.ui_language = "en-US"
    en = prompt_json(card)["questions"][0]
    assert en["options"] == zh["options"]
    assert en["optionLabels"][1] == "Allow this tool for the rest of this session"
    assert en["question"] == "Allow demo to run a tool?\nArguments: name=sample"
    assert reply_for(plan, [[selected]])["_meta"] == {"persist": "session"}
    answered = plan.views[0].display_answer(selected)
    assert answered == en["optionLabels"][1]
    desktop_language.ui_language = "zh-CN"
    assert messages.current_text(answered) == zh["optionLabels"][1]
    raw = plan_of(
        {"mode": "form", "requestedSchema": {"properties": {"id": {"enum": [selected, "other"]}}}}
    )
    original = prompt_json(QuestionPrompt("q2", "call", raw.views))["questions"][0]
    assert "optionLabels" not in original and original["options"][0] == selected
    assert reply_for(raw, [[selected]])["content"] == {"id": selected}


def test_malformed_identity_file_notices_keep_paths_and_localize_each_problem(
    tmp_path, desktop_language
):
    from types import SimpleNamespace

    from core.fusion.team.expert import ExpertDirectory

    (tmp_path / "a.md").write_text("---\nname: Unknown\n---\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("---\nname: A\nname: B\n---\n", encoding="utf-8")
    notices = []
    directory = ExpertDirectory(
        lambda: SimpleNamespace(expert_overrides=tmp_path),
        registry=lambda: None,
        notice=notices.append,
    )
    assert directory.identities.get("Coder") is not None
    (notice,) = notices
    assert (
        notice == "Fusion 身份配置：\na.md：未知身份：Unknown。\nb.md：身份文件头的 name 字段重复。"
    )
    desktop_language.ui_language = "en-US"
    assert messages.current_text(notice) == (
        "Fusion identity configuration:\na.md: Unknown identity: Unknown.\nb.md: Duplicate front matter field: name."
    )


def test_python_scan_catches_display_literals_missing_keys_and_arguments_but_not_model_text():
    from scripts.check_localization import problems

    source = '''
# 注释
"""文档"""
DEFAULT_PROMPT = "请查看附件。"
notice = "Hardcoded notice"
session.transcript.add_notice(f"Hello {name}")
model = "未登记文本"
ui_text("absent")
ui_text("rating", wrong=1)
ui_text("rating", count=1)
'''
    found = problems("core/prompt/attachment.py", source, {"rating": "{count} points"})
    assert len(found) == 5
    for problem in (
        "Hardcoded notice",
        "Hello",
        "未登记文本",
        "missing key absent",
        "rating needs count",
    ):
        assert any(problem in line for line in found)
    assert (
        len(problems("desktop/ui/sample.py", 'payload = {"text": "Save now", "title": "关闭"}', {}))
        == 2
    )


def test_the_same_business_error_reads_in_both_languages_with_its_arguments():
    assert message("installer.launch_error", language="zh-CN", detail="E1") == "安装或启动失败：E1"
    assert (
        message("installer.launch_error", language="en", detail="E1")
        == "Installation or startup failed: E1"
    )
    assert message("fusion.task.push", language="zh-CN") == "启动任务"
    assert message("fusion.task.push", language="en-US") == "Starting task"


@pytest.mark.parametrize(
    "line",
    [
        'a.b: "one"\na.b: "two"',  # duplicate key
        'A.b: "upper case key"',  # not a key
        "a.b: unquoted",  # not JSON
        'a.b: ""',  # empty text
        'a.b: "broken {brace"',  # stray brace
        'a.b: "{Bad} argument"',  # invalid argument name
        "a.b: 7",  # not a string
    ],
)
def test_invalid_entries_are_refused(line):
    with pytest.raises(CatalogError):
        read_catalog("# heading\n\n" + line)


def test_comments_blank_lines_and_json_escapes_are_read():
    assert read_catalog('# t\n\nx.y: "line\\nnext \\"q\\" {name}"\n') == {
        "x.y": 'line\nnext "q" {name}'
    }


def _write(root, name, text):
    (root / f"{name}.md").write_text(text, encoding="utf-8")


def test_a_release_refuses_mismatched_keys_or_arguments(tmp_path):
    _write(tmp_path, BASE, 'a.b: "Hi {name}"\nc.d: "Bye"')
    _write(tmp_path, "zh-CN", 'a.b: "你好 {name}"')
    with pytest.raises(CatalogError, match="catalog.keys"):
        catalogs.__wrapped__(tmp_path)
    _write(tmp_path, "zh-CN", 'a.b: "你好 {user}"\nc.d: "再见"')
    with pytest.raises(CatalogError, match="catalog.arguments"):
        catalogs.__wrapped__(tmp_path)
    _write(
        tmp_path, "zh-CN", 'a.b: "{name}，你好"\nc.d: "再见"'
    )  # a translation may move an argument
    assert catalogs.__wrapped__(tmp_path)["zh-CN"]["a.b"] == "{name}，你好"


def test_a_new_language_is_a_new_file_and_no_code(tmp_path, monkeypatch):
    for name in ("en-US", "zh-CN"):
        (tmp_path / f"{name}.md").write_bytes((messages.ROOT / f"{name}.md").read_bytes())
    french = (
        (messages.ROOT / "en-US.md")
        .read_text(encoding="utf-8")
        .replace('"Starting task"', '"Démarrage de la tâche"')
    )
    _write(tmp_path, "fr-FR", french)
    monkeypatch.setattr(messages, "catalogs", lambda: catalogs.__wrapped__(tmp_path))
    assert message("fusion.task.push", language="fr-FR") == "Démarrage de la tâche"
    assert language_of("fr") == "fr-FR"


def test_language_choice_and_missing_entries_fall_back(monkeypatch, caplog):
    assert language_of("zh-CN", "en-US") == "zh-CN"
    assert language_of(None, "zh-CN") == "zh-CN"  # no explicit choice: a supported system language
    assert language_of("xx", "yy") == BASE  # neither supported: the base
    base = {"only.base": "Base text", "both": "Both"}
    monkeypatch.setattr(messages, "catalogs", lambda: {BASE: base, "zh-CN": {"both": "都有"}})
    assert message("only.base", language="zh-CN") == "Base text"
    with caplog.at_level("WARNING"):
        assert message("nowhere.at_all", language="zh-CN") == "nowhere.at_all"
    assert "nowhere.at_all" in caplog.text
