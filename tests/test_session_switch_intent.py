# --------------------------------------------------------------------------
# Info      :   Check durable switch choices without a desktop, backend or live account.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A choice may not open a model; only an explicit dispatch receives a send callback.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from unittest.mock import Mock

import pytest

from core.session.record.history import ConversationHistory
from core.session.input.messages import DeliveryRejected, DeliveryUncertain
from core.session.binding.switch_intent import SelectionError, SwitchIntent


def choice(model):
    return {"model": model, "settings": {"model": model}, "attachments": [], "overLimit": False}


@pytest.mark.parametrize(
    "recovery", ["alias", "not-linked", "reselected", "same-selection", "foreign"]
)
def test_interrupted_move_restores_destination_without_executing_or_cleaning_on_browse(
    tmp_path, recovery
):
    store = ConversationHistory(tmp_path / "history")
    project = str(tmp_path / "project")
    before = SwitchIntent(project, store)
    old, new = "cg:previous", "dv:current"
    target = choice("model-b")
    before.select(old, {**target, "speed": "transient"})
    before.stage(old, new)
    if recovery == "reselected":
        before.select(old, choice("different"))
    if recovery == "same-selection":
        before.select(old, target)
    if recovery == "foreign":
        SwitchIntent(str(tmp_path / "other"), store).select(old, target)
    old_data = store.load("pending-switch:" + old)
    assert old_data["target"] and "speed" not in old_data["target"]
    after = SwitchIntent(project, store)
    after.restore(new, aliases=() if recovery == "not-linked" else (old,))
    assert store.load("pending-switch:" + old) == old_data
    if recovery == "not-linked":
        assert after.target is None
        with pytest.raises(SelectionError, match="session.selection.read"):
            after.dispatch(new, lambda: pytest.fail("staging is not publication"))
        assert store.load("pending-switch:" + new)["target"] == target
        return
    assert after.target == target
    send = Mock(return_value=True)
    assert after.dispatch(new, send) and after.target is None
    send.assert_called_once_with()
    assert store.load("pending-switch:" + new)["target"] is None
    assert store.load("pending-switch:" + old)["target"] == (
        None if recovery == "alias" else old_data["target"]
    )


def test_unknown_delivery_consumes_once_but_explicit_rejection_preserves_choice(tmp_path):
    store = ConversationHistory(tmp_path)
    intent = SwitchIntent(str(tmp_path), store)
    previous, current = intent.begin_choice(), intent.begin_choice()
    assert not intent.current_choice(previous) and intent.current_choice(current)
    row, target = "cg:source", choice("target")
    intent.select(row, target)
    assert not intent.current_choice(current)
    assert not intent.dispatch(row, lambda: False)
    assert intent.target == target == store.load("pending-switch:" + row)["target"]
    with pytest.raises(DeliveryRejected, match="input.delivery.changed"):
        intent.dispatch(row, Mock(side_effect=DeliveryRejected("input.delivery.changed")))
    assert intent.target == target == store.load("pending-switch:" + row)["target"]
    send = Mock(side_effect=OSError("receipt lost"))
    with pytest.raises(DeliveryUncertain, match="input.delivery.unknown"):
        intent.dispatch(row, send)
    send.assert_called_once_with()
    restored = SwitchIntent(str(tmp_path), store)
    restored.restore(row)
    assert restored.target is intent.target is None


@pytest.mark.parametrize(
    "change",
    [
        {"settings": {"model": "other"}},
        {"settings": {"model": "selected", "cwd": "relative"}},
        {"settings": {"model": "selected", "autonomy": ["full"]}},
        {"attachments": ["\0"]},
        {"model": "x" * 4097},
        {"overLimit": 1},
    ],
)
def test_invalid_edit_leaves_stored_selection_byte_identical(tmp_path, change):
    store = ConversationHistory(tmp_path)
    intent = SwitchIntent(str(tmp_path), store)
    row, target = "cg:source", choice("selected")
    intent.select(row, target)
    path = next(tmp_path.glob("*.json"))
    initial = path.read_bytes()
    with pytest.raises(SelectionError):
        intent.select(row, {**target, **change})
    assert intent.target == target and path.read_bytes() == initial


@pytest.mark.parametrize("case", ["relative-project", "uncommitted-link", "oversized"])
def test_unreadable_selection_is_read_only_and_does_not_fall_back_to_source(tmp_path, case):
    store = ConversationHistory(tmp_path)
    intent = SwitchIntent(str(tmp_path), store)
    row = "cg:source"
    record = {"project": str(tmp_path), "turns": [], "target": choice("selected")}
    if case == "relative-project":
        record["project"] = "."
    if case == "uncommitted-link":
        record["previousRow"] = row
    store.save("pending-switch:" + row, record)
    path = next(tmp_path.glob("*.json"))
    if case == "oversized":
        with path.open("ab") as f:
            f.write(b" " * (1 << 20))
    initial = path.read_bytes()
    intent.restore(row, aliases=(row,))
    with pytest.raises(SelectionError):
        intent.dispatch(row, lambda: pytest.fail("no execution on unreadable selection"))
    assert path.read_bytes() == initial


def test_malformed_choice_blocks_dispatch_until_explicit_reselection(tmp_path):
    store = ConversationHistory(tmp_path)
    row = "cg:source"
    store.save(
        "pending-switch:" + row,
        {"project": str(tmp_path), "turns": [], "target": {"model": "partial"}},
    )
    intent = SwitchIntent(str(tmp_path), store)
    intent.restore(row)
    with pytest.raises(SelectionError, match="session.selection.read"):
        intent.dispatch(row, lambda: pytest.fail("cannot use the old model instead"))
    assert store.load("pending-switch:" + row)["target"] == {"model": "partial"}
    intent.select(row, None)
    assert intent.dispatch(row, lambda: True)
