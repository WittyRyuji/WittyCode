# --------------------------------------------------------------------------
# Info      :   The automatic SVG subset rebuilds static charts and rejects unsupported input.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The automatic SVG subset rebuilds static charts and rejects unsupported input."""

import pytest

from desktop.ui.media.inline_svg import SvgProblem, static_svg


CHART = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 300">
<style>.curve{fill:none;stroke:#168abc;stroke-width:2} text{font-size:16px}</style>
<rect x="0" y="0" width="600" height="300" fill="white"/>
<text x="24" y="28">计划难度：中文曲线</text>
<path d="M 48 58 V 240 H 560" fill="none" stroke="#455566"/>
<path class="curve" d="M 48 210 C 170 190 350 90 550 78"/>
<path d="M 48 210 C 210 210 410 165 550 48" fill="none" stroke="#b34d22" stroke-width="3"/>
<text x="48" y="274">图例：</text>
<path class="curve" d="M 108 269 h 28"/><text x="144" y="274">方案甲</text>
<path d="M 255 269 h 28" stroke="#b34d22" stroke-width="3"/><text x="291" y="274">方案乙</text>
</svg>""".encode("utf-8")


def test_chart_is_rebuilt_with_finite_intrinsic_size():
    clean = static_svg(CHART, max_pixels=16_000_000)
    assert "中文曲线".encode() in clean and "图例".encode() in clean
    assert b'width="600"' in clean and b'height="300"' in clean
    assert b"<path" in clean and b"<style>" in clean


@pytest.mark.parametrize(
    "body",
    [
        "<script>alert(1)</script>",
        "<foreignObject/>",
        '<image href="https://example.invalid/a.png"/>',
        '<path d="M0 0" onload="alert(1)"/>',
        '<path d="M0 0" fill="url(#paint)"/>',
        '<style>@import "https://example.invalid/a.css";</style>',
        "<style>path{fill:url(https://example.invalid/a)}</style>",
        '<animate attributeName="x"/>',
        '<use href="#x"/>',
        '<path d="M0 0">',
    ],
)
def test_active_external_or_malformed_content_is_rejected(body):
    data = f'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">{body}</svg>'
    with pytest.raises(SvgProblem):
        static_svg(data.encode(), max_pixels=16_000_000)


@pytest.mark.parametrize(
    "data",
    [
        b'<!DOCTYPE svg [<!ENTITY x "hello">]><svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>',
        b'<?xml-stylesheet href="https://example.invalid/a"?><svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="4001" height="4000"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1">'
        + b"<g>" * 33
        + b"</g>" * 33
        + b"</svg>",
        b"\xff",
    ],
)
def test_document_and_resource_limits(data):
    with pytest.raises(SvgProblem):
        static_svg(data, max_pixels=16_000_000)
