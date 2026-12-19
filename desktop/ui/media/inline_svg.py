# --------------------------------------------------------------------------
# Info      :   Bounded, static SVG subset for assistant-body images, not for the file panel.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Use the owning subsystem to bind this module to a project or turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bounded, static SVG subset for assistant-body images, not for the file panel.

No references (even local fragments), animation, embedded documents, or paint servers. CSS is
limited to simple selectors and literal presentation values, not general-purpose CSS. Only the
rebuilt XML is sent to Chromium, and the renderer displays it in image mode.
"""

from __future__ import annotations

import re
from xml.etree.ElementTree import TreeBuilder, tostring
from xml.parsers import expat

from desktop.ui.service.errors import AppError

_NS = "http://www.w3.org/2000/svg"
_XML = "http://www.w3.org/XML/1998/namespace"
_SPACE = " \t\r\n"
_MAX_SIDE = 16_384
_MAX_DEPTH = 32
_MAX_ELEMENTS = 4_096
_MAX_TEXT = 64 * 1024
_MAX_CSS = 32 * 1024
_MAX_RULES = 128
_MAX_GEOMETRY = 65_536
_MAX_COORD = 1_000_000

_TEXT = {"text", "tspan", "title", "desc"}
_POS = set("x y dx dy".split())
_GEOMETRY = {
    "svg": {"viewBox", "width", "height", "preserveAspectRatio"},
    "g": set(),
    "path": {"d"},
    "rect": {"x", "y", "width", "height", "rx", "ry"},
    "circle": {"cx", "cy", "r"},
    "ellipse": {"cx", "cy", "rx", "ry"},
    "line": {"x1", "y1", "x2", "y2"},
    "polyline": {"points"},
    "polygon": {"points"},
    "text": _POS,
    "tspan": _POS,
}
_META = {"aria-label", "aria-labelledby", "aria-describedby", "role"}
_KEYWORDS = {
    "baseline-shift": {"baseline", "sub", "super"},
    "fill-rule": {"nonzero", "evenodd"},
    "font-style": {"normal", "italic", "oblique"},
    "font-variant-numeric": {"normal", "tabular-nums", "lining-nums"},
    "font-weight": {"normal", "bold", "bolder", "lighter", *(str(i) for i in range(100, 901, 100))},
    "stroke-linecap": {"butt", "round", "square"},
    "stroke-linejoin": {"miter", "round", "bevel"},
    "text-anchor": {"start", "middle", "end"},
}
_PAINT = {"color", "fill", "stroke"}
_OPACITY = {"opacity", "fill-opacity", "stroke-opacity"}
_LENGTHS = {"font-size", "stroke-width", "stroke-dashoffset", "stroke-miterlimit"}
_PRESENTATION = _KEYWORDS.keys() | _PAINT | _OPACITY | _LENGTHS | {"stroke-dasharray"}
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
_SCALAR = re.compile(_NUMBER)
_LENGTH = re.compile(rf"({_NUMBER})(?:px)?")
_PATH_TOKEN = re.compile(rf"[MmLlHhVvCcSsQqTtAaZz]|{_NUMBER}")
_SPLIT = re.compile(r"[ \t\r\n,]+")
_ASPECT = re.compile(r"none|x(?:Min|Mid|Max)Y(?:Min|Mid|Max)(?:[ \t]+(?:meet|slice))?")
_NAME = r"[a-zA-Z_][a-zA-Z0-9_-]{0,63}"
_CLASS = re.compile(rf"{_NAME}(?:[ \t]+{_NAME}){{0,7}}")
_SELECTOR = re.compile(
    rf"(?:(?:{'|'.join(_GEOMETRY)})(?:[.#]{_NAME}){{0,3}}|(?:[.#]{_NAME}){{1,3}})"
)
_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|[a-zA-Z]{1,32}")
_FAMILY = re.compile(r"""(?:"[\w -]+"|'[\w -]+'|[\w-]+(?: [\w-]+)*)""")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_TRANSFORM = re.compile(r"([a-zA-Z]+)[ \t]*\(([^()]*)\)")
_TRANSFORM_ARITY = {
    "matrix": {6},
    "translate": {1, 2},
    "scale": {1, 2},
    "rotate": {1, 3},
    "skewX": {1},
    "skewY": {1},
}
_PRESENTATION.add("font-family")


class SvgProblem(AppError, ValueError):
    """An SVG could not be accepted for automatic preview."""


def _deny(*_args: object) -> None:
    raise SvgProblem("media.svg.invalid")


def _limit() -> None:
    raise SvgProblem("media.svg.limit")


def _number(value: str, *, length: bool = False) -> float:
    match = (_LENGTH if length else _SCALAR).fullmatch(value) if len(value) <= 24 else None
    if match is None:
        _deny()
    result = float(match[1] if length else match[0])
    if not -_MAX_COORD <= result <= _MAX_COORD:
        _limit()
    return result


def _numbers(value: str, maximum: int, *, length: bool = False) -> list[float]:
    parts = _SPLIT.split(value.strip(_SPACE), maxsplit=maximum)
    if len(parts) > maximum:
        _limit()
    return [_number(part, length=length) for part in parts]


def _dimensions(attrs: dict[str, str], max_pixels: int) -> None:
    def check(w: float, h: float) -> None:
        if not (0 < w <= _MAX_SIDE and 0 < h <= _MAX_SIDE and w * h <= max_pixels):
            raise SvgProblem("media.svg.pixels")

    width = _number(attrs["width"], length=True) if "width" in attrs else None
    height = _number(attrs["height"], length=True) if "height" in attrs else None
    if "viewBox" in attrs:
        view = _numbers(attrs["viewBox"], 4)
        if len(view) != 4:
            _deny()
        _, _, w, h = view
        check(w, h)
        if width is None:
            width = w if height is None else height * w / h
        if height is None:
            height = width * h / w
    if width is None or height is None:
        _deny()
    check(width, height)
    # Give the img a finite intrinsic size even when the input only has a viewBox.
    attrs.update(width=f"{width:.12g}", height=f"{height:.12g}")
    if "preserveAspectRatio" in attrs and not _ASPECT.fullmatch(attrs["preserveAspectRatio"]):
        _deny()


def _presentation(name: str, value: str) -> None:
    if name in _KEYWORDS:
        valid = value in _KEYWORDS[name]
    elif name in _PAINT:
        valid = _COLOR.fullmatch(value)
    elif name in _OPACITY:
        valid = 0 <= _number(value) <= 1
    elif name in _LENGTHS:
        bound = -4096 if name == "stroke-dashoffset" else 0
        valid = bound <= _number(value, length=True) <= 4096
    elif name == "stroke-dasharray":
        valid = value == "none" or all(
            n == 0 or 0.1 <= n <= 4096 for n in _numbers(value, 16, length=True)
        )
    elif name == "font-family":
        families = value.split(",")
        valid = len(families) <= 8 and all(_FAMILY.fullmatch(f.strip(_SPACE)) for f in families)
    else:
        valid = False
    if not valid:
        _deny()


def _declarations(css: str) -> str:
    items = css.strip(_SPACE).removesuffix(";").split(";", 32)
    if len(items) > 32:
        _limit()
    result: list[str] = []
    for item in items:
        name, colon, value = (part.strip(_SPACE) for part in item.partition(":"))
        if not colon or len(value) > 512:
            _deny()
        _presentation(name, value)
        result.append(f"{name}:{value}")
    return ";".join(result)


def _transform(value: str) -> None:
    pos = 0
    for _ in range(8):
        match = _TRANSFORM.match(value, pos)
        if match is None:
            _deny()
        arity = _TRANSFORM_ARITY.get(match[1], set())
        if not arity or len(_numbers(match[2], max(arity))) not in arity:
            _deny()
        pos = match.end()
        while pos < len(value) and value[pos] in _SPACE + ",":
            pos += 1
        if pos == len(value):
            return
    _limit()


class _StaticSvg:
    def __init__(self, max_pixels: int) -> None:
        self.tree = TreeBuilder()
        self.parents: list[str] = []
        self.stylesheet: list[str] = []
        self.elements = self.text = self.css = self.rules = self.geometry = 0
        self.max_pixels = max_pixels

    def start(self, qualified: str, attrs: dict[str, str]) -> None:
        ns, _, tag = qualified.partition(" ")
        parent = self.parents[-1] if self.parents else None
        if ns != _NS or (tag == "svg") != (parent is None):
            _deny()
        if tag == "style":
            if parent != "svg":
                _deny()
        elif tag not in _GEOMETRY and tag not in _TEXT:
            _deny()
        if parent in {"style", "title", "desc"}:
            _deny()
        if parent in {"text", "tspan"} and tag not in {"tspan", "title", "desc"}:
            _deny()
        if tag == "tspan" and parent not in {"text", "tspan"}:
            _deny()
        if parent not in {None, "svg", "g", "text", "tspan"} and tag not in {"title", "desc"}:
            _deny()

        self.elements += 1
        if self.elements > _MAX_ELEMENTS or len(self.parents) >= _MAX_DEPTH or len(attrs) > 32:
            _limit()
        clean = {self._attr(tag, key, value): value for key, value in attrs.items()}
        if tag == "svg":
            _dimensions(clean, self.max_pixels)
            clean["xmlns"] = _NS
        self.parents.append(tag)
        self.tree.start(tag, clean)

    def _attr(self, tag: str, key: str, value: str) -> str:
        if len(value) > (32_768 if key in {"d", "points"} else 1024):
            _limit()
        if tag == "style":
            if key != "type" or value != "text/css":
                _deny()
        elif key == f"{_XML} lang":
            return "xml:lang"
        elif key == f"{_XML} space" and value in {"default", "preserve"}:
            return "xml:space"
        elif key in _META:
            pass
        elif key == "id" and re.fullmatch(_NAME, value):
            pass
        elif key == "class" and _CLASS.fullmatch(value):
            pass
        elif key == "style" and tag in _GEOMETRY:
            self._css_size(value)
            _declarations(value)  # Every declaration must match the same literal subset as <style>.
        elif key in _PRESENTATION and tag in _GEOMETRY:
            _presentation(key, value.strip(_SPACE))
        elif key == "transform" and tag in _GEOMETRY and tag != "svg":
            _transform(value.strip(_SPACE))
        elif key in _GEOMETRY.get(tag, ()):
            if key in {"d", "points"}:
                self._path(key, value)
            elif tag != "svg":
                _number(value.strip(_SPACE), length=True)
        else:
            _deny()
        return key

    def _path(self, key: str, value: str) -> None:
        value = value.strip(_SPACE)
        if key == "points":
            count = len(_numbers(value, 8192))
            if count % 2:
                _deny()
            self.geometry += count
        else:
            if not value.startswith(("M", "m")):
                _deny()
            end = 0
            for token in _PATH_TOKEN.finditer(value):
                if value[end : token.start()].strip(_SPACE + ","):
                    _deny()
                word = token[0]
                if not (len(word) == 1 and word.isalpha()):
                    _number(word)
                self.geometry += 1
                end = token.end()
            if end != len(value):
                _deny()
        if self.geometry > _MAX_GEOMETRY:
            _limit()

    def _css_size(self, value: str) -> None:
        self.css += len(value)
        if self.css > _MAX_CSS:
            _limit()

    def data(self, text: str) -> None:
        tag = self.parents[-1] if self.parents else None
        if tag == "style":
            self._css_size(text)
            self.stylesheet.append(text)
        elif tag in _TEXT:
            self.text += len(text)
            if self.text > _MAX_TEXT:
                _limit()
            self.tree.data(text)
        elif text.strip(_SPACE):
            _deny()

    def end(self, _qualified: str) -> None:
        tag = self.parents.pop()
        if tag == "style":
            css = "".join(self.stylesheet).strip(_SPACE)
            self.stylesheet.clear()
            out = []
            while css:
                self.rules += 1
                if self.rules > _MAX_RULES:
                    _limit()
                rule = _RULE.match(css)
                if rule is None:
                    _deny()
                selectors = [s.split() for s in rule[1].split(",", 8)]
                if len(selectors) > 8 or any(
                    not (1 <= len(words) <= 4) or not all(_SELECTOR.fullmatch(w) for w in words)
                    for words in selectors
                ):
                    _deny()
                out.append(",".join(" ".join(words) for words in selectors))
                out.extend(("{", _declarations(rule[2]), "}"))
                css = css[rule.end() :].lstrip(_SPACE)
            self.tree.data("".join(out))
        self.tree.end(tag)


def _namespace(_prefix: str | None, uri: str | None) -> None:
    if uri not in {_NS, _XML}:
        _deny()


def _declaration(version: str, encoding: str | None, _standalone: int) -> None:
    if version != "1.0" or (encoding is not None and encoding.lower() != "utf-8"):
        _deny()


def static_svg(data: bytes, *, max_pixels: int) -> bytes:
    """Validate a byte-bounded read; reject the entire image rather than dropping unsafe parts."""
    target = _StaticSvg(max_pixels)
    parser = expat.ParserCreate(encoding="UTF-8", namespace_separator=" ")
    parser.XmlDeclHandler = _declaration
    parser.StartNamespaceDeclHandler = _namespace
    parser.StartDoctypeDeclHandler = _deny
    parser.EntityDeclHandler = _deny
    parser.ExternalEntityRefHandler = _deny
    parser.ProcessingInstructionHandler = _deny
    parser.StartElementHandler = target.start
    parser.EndElementHandler = target.end
    parser.CharacterDataHandler = target.data
    try:
        parser.Parse(data.decode("utf-8-sig"), True)
    except (UnicodeError, expat.ExpatError) as error:
        raise SvgProblem("media.svg.encoding") from error
    return tostring(target.tree.close(), encoding="utf-8")
