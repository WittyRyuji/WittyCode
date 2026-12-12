# --------------------------------------------------------------------------
# Info      :   Match a staged native handoff to its committed logical archive entry.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Read only the indicated manifest; never open an engine or rebuild the locator.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from core.session.archive.manifest import ArchiveError, SID, read_manifest
from core.session.binding.identity import row_id


@dataclass(frozen=True, slots=True)
class NativeHandoff:
    sid: str
    native: str
    receipt: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not (
            isinstance(self.sid, str)
            and SID.fullmatch(self.sid)
            and isinstance(self.native, str)
            and self.native
            and isinstance(self.receipt, str)
            and re.fullmatch(r"[a-f0-9]{32}", self.receipt)
        ):
            raise ArchiveError("Invalid native handoff evidence")

    def evidence(self) -> dict[str, str]:
        return {"sid": self.sid, "native": self.native, "receipt": self.receipt}

    @classmethod
    def require_entry(cls, root: Path, row: str, evidence: object) -> None:
        if not isinstance(evidence, dict):
            raise ArchiveError("Missing native handoff evidence")
        saved = cls(*(evidence.get(k) for k in ("sid", "native", "receipt")))
        if row != row_id("devin", saved.native):
            raise ArchiveError("Native handoff belongs to another saved session")
        manifest = read_manifest(root, saved.sid)
        entry = next(reversed(manifest["timeline"]), None)
        if isinstance(entry, dict) and entry.get("handoff") == saved.receipt:
            identity = {
                "backend": "devin",
                "connection": "devin",
                "native": saved.native,
                "iid": entry.get("iid"),
            }
            if (
                all(entry.get(key) == value for key, value in identity.items())
                and manifest.get("current") == {"backend": "devin", "iid": identity["iid"]}
                and identity in manifest["identities"]
            ):
                return
        raise ArchiveError("No committed archive entry for this native handoff")
