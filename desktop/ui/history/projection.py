# --------------------------------------------------------------------------
# Info      :   Render an already authorized checkpoint page without opening its backing files.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Session owns cursor validation and reads; display identifiers are scoped to each turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.session.record import replay as saved_history
from core.session.view.transcript import Transcript
from desktop.ui.page.turn_window import TurnPage
from desktop.ui.page.viewmodel import turn_json


def read_projected(read, key, cursor=None, *, project, registry, binding=None, thumbnail=None):
    page = read(key, cursor, project=project, binding=binding)
    if page is None:
        return None
    turns, attachments = [], {}
    saved = page.session
    for i, (record, items) in enumerate(page.turns, page.cursor.end):
        builder = Transcript()
        turn = saved_history.build_turn(builder, registry, saved, i, record, items)
        shown = turn_json(turn, thumbnail)
        for block in shown["blocks"]:
            for chip in block.get("attachments", ()):
                original = builder.attachment(chip["id"])
                chip["id"] = f"{key}:{i}:{chip['id']}"
                attachments[chip["id"]] = original
        shown["id"] = f"history-{i + 1}"
        turns.append(shown)
    return TurnPage(turns, page.cursor, page.meta, attachments)
