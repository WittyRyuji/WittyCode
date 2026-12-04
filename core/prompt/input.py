# --------------------------------------------------------------------------
# Info      :   Freeze the submitted text and selected attachments before session delivery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Keep the exact draft for naming and recovery; send only the normalized message.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from core.prompt.attachment import Attachment, Overage, overage, too_many


class InvalidInput(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SubmittedInput:
    raw: str
    attachments: tuple[Attachment, ...]

    @property
    def text(self) -> str:
        return self.raw.strip()

    @classmethod
    def select(
        cls, raw: str, drafts: Sequence[Attachment], ids: Sequence[str] | None
    ) -> SubmittedInput:
        if ids is None:
            return cls(raw, tuple(drafts))
        wanted = set(ids)
        selected = tuple(a for a in drafts if a.id in wanted)
        if {a.id for a in selected} != wanted:
            raise InvalidInput("所选附件已改变，请重新确认后发送。")
        return cls(raw, selected)

    def confirm_size(self, carried: Sequence[Attachment], *, confirmed: bool) -> Overage | None:
        held = overage((*carried, *self.attachments))
        if held.beyond_ceiling:
            raise InvalidInput(too_many(held))
        return held if held.over and not confirmed else None

    def remaining(self, drafts: Sequence[Attachment]) -> list[Attachment]:
        # Local numbers can be reused by a new binding while delivery is pending.
        selected = set(self.attachments)
        return [attachment for attachment in drafts if attachment not in selected]
