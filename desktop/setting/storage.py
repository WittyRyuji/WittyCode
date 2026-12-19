# --------------------------------------------------------------------------
# Info      :   Combine managed profile occupancy with the archive quota and the desktop preferences.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Only the writer checks capacity inside its transaction; editing settings does not reclaim data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

from desktop.localization.messages import message
from core.session.storage import policy as storage_policy
from desktop.ui.page.cache import Cache
from core.session.storage.meter import ArchiveMeter
from desktop.setting.profile import AppSettings
from desktop.ui.service.errors import AppError


class StorageSettings:
    def __init__(
        self, settings: AppSettings, archive_root: Path, cache: Cache, memory_index: Path | None
    ) -> None:
        self.settings, self.cache, self.memory_index = settings, cache, memory_index
        self.quota = storage_policy.ArchiveQuota(self._storage_policy, self._profile_bytes)
        self.meter = ArchiveMeter(archive_root, gate=self.quota.check)

    def _storage_policy(self) -> storage_policy.StoragePolicy:
        return storage_policy.StoragePolicy(
            self.settings.storage_max_bytes,
            dict(self.settings.storage_shares),
            self.settings.storage_alert_at,
            self.settings.storage_full_policy,
            tuple(self.settings.storage_autoclean),
        )

    @staticmethod
    def _managed_file_bytes(path: Path) -> int:
        try:
            info = path.lstat()
        except OSError:
            return 0
        return info.st_size if stat.S_ISREG(info.st_mode) else 0

    def _profile_bytes(self) -> tuple[int | None, int]:
        """Report only the managed UI cache and rebuildable memory index; never inspect a project."""
        cache_bytes = None
        if self.cache.enabled and self.cache.folder is not None:
            total = sum(
                self._managed_file_bytes(path)
                for path in (self.cache.folder / "sessions").glob("*.json")
            )
            cache_bytes = total + self._managed_file_bytes(self.cache.folder / "index.json")
        elif self.cache.folder is None:
            cache_bytes = 0
        index_bytes = 0
        if self.memory_index is not None:
            index = self.memory_index
            index_bytes += sum(
                self._managed_file_bytes(index.with_name(index.name + suffix))
                for suffix in ("", "-wal", "-shm", "-journal")
            )
        return cache_bytes, index_bytes

    def view(self) -> dict[str, Any]:
        """The Storage page: the split and cap, real occupancy where the application measures it,
        and the metered archive's scope — root, boundary, unmetered entries, cleanup support."""
        view = storage_policy.report(self._storage_policy(), self.quota.usage(self.meter.usage()))
        archive = self.meter.describe()
        archive["cleanup"] = {kind: message(key) for kind, key in archive["cleanup"].items()}
        view["managed"] = {"archive": archive}
        return view

    def update(self, params: dict[str, Any]) -> None:
        key, value = params.get("key"), params.get("value")
        s = self.settings
        if (
            key == "maxBytes"
            and type(value) is int
            and storage_policy.MAX_BYTES_RANGE[0] <= value <= storage_policy.MAX_BYTES_RANGE[1]
        ):
            s.storage_max_bytes = value
        elif key == "shares":
            shares = storage_policy.shares_from(value)
            if shares is None:
                raise AppError("app.settings.percent")
            s.storage_shares = shares
        elif (
            key == "alertAt"
            and type(value) is int
            and storage_policy.ALERT_RANGE[0] <= value <= storage_policy.ALERT_RANGE[1]
        ):
            s.storage_alert_at = value
        elif key == "fullPolicy" and value in storage_policy.FULL_POLICIES:
            s.storage_full_policy = value
        elif key == "autoclean":
            picks = storage_policy.autoclean_from(value)
            if picks is None:
                raise AppError("session.setting.invalid")
            s.storage_autoclean = picks
        else:
            raise AppError("session.setting.invalid")
