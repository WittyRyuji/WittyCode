# --------------------------------------------------------------------------
# Info      :   Refresh Fusion reference profiles from one shared public source per batch.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Public ratings and advisory benchmarks have independent receipts; neither executes a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from core.fusion.reference import aa_catalog, profiles


class ProfileRefresh:
    def __init__(self, root: Path, native_names: Callable[[], Mapping[str, str]], *, source=None):
        self.root, self._native_names, self.source = root, native_names, source

    async def startup(self, models: Sequence[str]) -> None:
        await asyncio.gather(
            asyncio.to_thread(self._ratings, models, None),
            asyncio.to_thread(profiles.refresh_frontiercode, self.root, models),
        )

    async def added(self, names: Mapping[str, str]) -> None:
        await asyncio.to_thread(self._ratings, tuple(names), names)

    def _ratings(self, models: Sequence[str], added: Mapping[str, str] | None) -> None:
        lookup = (self.source or aa_catalog.source)()
        native = added

        def rating(model: str):
            nonlocal native
            if model.startswith("api:"):
                if native is None:
                    native = self._native_names()
                model = native.get(model, model)
            return lookup(model)

        profiles.refresh(self.root, models, rating, include_saved=added is None)
