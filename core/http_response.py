# --------------------------------------------------------------------------
# Info      :   Represent a buffered HTTP response without choosing its transport or authentication policy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Provider and extension clients interpret statuses and enforce their own bounds.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import json
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body.strip() else None
