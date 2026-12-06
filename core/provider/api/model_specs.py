# --------------------------------------------------------------------------
# Info      :   Documented context windows for exact API model ids, not guesses based on a model…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-12
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Documented context windows for exact API model ids, not guesses based on a model family.

The bundled table is shared with the editor. Explicit provider limits always win; a gateway may impose a smaller window
than the original model. No network request, credential or other agent's configuration is needed to read this table.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _models() -> dict[str, dict]:
    return json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))["models"]


def known_window(model_id: str) -> int | None:
    return _models().get(model_id.strip(), {}).get("contextWindow")


def long_context_threshold(model_id: str) -> int | None:
    """Documented API pricing boundary for exact ids only; subscription usage is not subject to it."""
    return _models().get(model_id.strip(), {}).get("longContextThreshold")


def economic_window(spec, window: int | None) -> int | None:
    """Only documented, direct API billing: do not impose an API surcharge policy on subscriptions/gateways."""
    from urllib.parse import urlsplit

    if spec is None or urlsplit(spec.base_url).hostname != "api.openai.com":
        return window
    threshold = long_context_threshold(spec.native)
    return min(window, threshold) if window and threshold else window
