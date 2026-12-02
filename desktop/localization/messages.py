# --------------------------------------------------------------------------
# Info      :   Keep backend-facing user notices in paired language tables.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Match format placeholders across every locale.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Localized notices shared by desktop tooling and profile setup."""

from __future__ import annotations

EN = {
    "data.invalid_layout": "Cannot confirm the active profile data layout.",
    "data.copy_conflict": "Existing candidate profile data do not match the original.",
    "data.changed_before_commit": "Profile data changed before layout commit.",
    "installer.launch_error": "Installation or startup failed: {detail}",
    "installer.unpacked": "Application files extracted.",
    "fusion.drive_unavailable": "Fusion Drive is temporarily unavailable; delegation can continue.",
}
ZH = {
    "data.invalid_layout": "无法确认当前用户数据目录。",
    "data.copy_conflict": "新目录中已有数据与原始数据不一致。",
    "data.changed_before_commit": "切换前用户数据发生了变化。",
    "installer.launch_error": "安装或启动失败：{detail}",
    "installer.unpacked": "程序文件已释放。",
    "fusion.drive_unavailable": "Fusion Drive 暂不可用；委派仍可继续。",
}


def message(key: str, *, language: str = "zh-CN", **values: object) -> str:
    """Format a known message without silently dropping a missing translation."""

    table = ZH if language.lower().startswith("zh") else EN
    return table[key].format_map(values)
