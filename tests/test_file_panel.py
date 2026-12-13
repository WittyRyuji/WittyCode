# --------------------------------------------------------------------------
# Info      :   Verify the preview command boundary without an application or model.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Use only a synthetic project and an isolated platform port.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from desktop.ui.media.file_panel import FilePanel, PreviewScope
from desktop.ui.service.errors import AppError
from desktop.ui.service.platform import Platform


def test_preview_reads_the_scoped_project_not_a_root_supplied_by_the_page(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "notes.txt").write_text("expected", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("wrong project", encoding="utf-8")
    scope = PreviewScope(str(project), lambda: True)
    panel = FilePanel(Mock(spec=Platform), {"tab": scope}.__getitem__, Mock())
    result = asyncio.run(
        panel.commands["files.read"]({"id": "tab", "path": "notes.txt", "project": str(tmp_path)})
    )
    assert result["text"] == "expected"
    assert "files.close_session" not in panel.commands


def test_html_opens_as_a_page_unless_the_reference_names_source_lines(tmp_path):
    (tmp_path / "report.HTM").write_text("<p>Report</p>")
    panel = FilePanel(
        Mock(spec=Platform), lambda _: PreviewScope(str(tmp_path), lambda: True), Mock()
    )
    shown = asyncio.run(panel.read({"id": "tab", "path": "report.HTM"}))
    assert (shown["kind"], shown["text"], shown["truncated"]) == ("html", "", False)
    source = asyncio.run(panel.read({"id": "tab", "path": "report.HTM:1"}))
    assert (source["kind"], source["line"], source["text"]) == ("text", 1, "<p>Report</p>")


def test_closed_scope_rejects_automatic_media_before_any_platform_action(tmp_path):
    platform = Mock(spec=Platform)
    panel = FilePanel(platform, lambda _: PreviewScope(str(tmp_path), lambda: False), Mock())
    with pytest.raises(AppError, match="会话已经关闭"):
        asyncio.run(
            panel.commands["files.inlineVideoPoster"](
                {"id": "tab", "path": "movie.mp4", "width": 80}
            )
        )
    assert platform.mock_calls == []
