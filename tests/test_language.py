# --------------------------------------------------------------------------
# Info      :   The language the models think in (``core/language``): the setting, the own loop's…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-12
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The language the models think in (``core/language``): the setting, the own loop's instructions, the other engines' hook."""

from __future__ import annotations

from pathlib import Path

from desktop.core import language
from desktop.core.harness.prompt import BASE, build_instructions
from core.extension.hooks import Hooks, PromptEvent
from desktop.setting.profile import AppSettings, settings_from_dict, settings_to_dict


def test_the_other_engines_are_asked_after_each_message_and_the_own_loop_is_not():
    on = {"value": True}
    hooks = Hooks()
    hooks.on_prompt(language.prompt_hook(lambda: on["value"]))
    for engine in ("codex", "devin", "droid"):
        assert hooks.prompt(PromptEvent(engine, "C:/p", "hi")).text == language.THINK_CHINESE
    assert hooks.prompt(PromptEvent("chatgpt", "C:/p", "hi")).text == "", (
        "the own loop has it in its instructions"
    )
    on["value"] = False
    assert hooks.prompt(PromptEvent("devin", "C:/p", "hi")).text == "", (
        "the setting is read at every message"
    )


def test_the_own_loop_s_instructions_ask_for_chinese_thinking_only_when_the_setting_is_on(
    tmp_path: Path,
):
    sections = {}
    asked = build_instructions(
        tmp_path, model="m", level="ask", think_chinese=True, sections=sections
    )
    plain = build_instructions(tmp_path, model="m", level="ask", think_chinese=False)
    assert language.THINK_CHINESE in asked and language.THINK_CHINESE not in plain
    answer_rule = next(
        line for line in BASE.splitlines() if line.startswith("- Answer in the language")
    )
    assert answer_rule in asked and sections["language"] == language.THINK_CHINESE
    assert sections["workflow"] == BASE and asked.startswith(BASE) and plain.startswith(BASE), (
        "language changes must not copy the workflow section"
    )


def test_the_rule_covers_later_steps_and_forbids_an_english_version_then_translation():
    rule = language.THINK_CHINESE
    assert "after tool calls" in rule and "every step" in rule
    assert "only once" in rule and "do not write an English version" in rule
    assert "code, commands, paths and identifiers unchanged" in rule


def test_the_setting_is_on_by_default_and_kept():
    assert AppSettings().think_chinese is True
    assert settings_from_dict({"think_chinese": False}).think_chinese is False
    assert settings_from_dict({"think_chinese": "no"}).think_chinese is True, (
        "a value of the wrong type is the default"
    )
    assert settings_to_dict(settings_from_dict({"think_chinese": False}))["think_chinese"] is False
