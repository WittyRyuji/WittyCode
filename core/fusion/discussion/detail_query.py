# --------------------------------------------------------------------------
# Info      :   Structured read-only queries, turn-local caches and coverage records.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Share one DetailQuery per DetailDispatch, and one ReadEvidence per question.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Queries locate evidence; only returned complete lines and complete coverage prove a receipt."""

from __future__ import annotations

import codecs
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re

from core.fusion.errors import WittyFusionError
from core.tool.file_inventory import project_files
from core.tool.file_search import MAX_GREP_FILE_BYTES
from core.tool.local_file import list_local, open_local

REPLY_CHARS = 14000
READ_BYTES = 512 * 1024
_STRING = {"type": "string"}


def _object(properties, required=None):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


_LIST_CURSOR = _object({"file": {"type": "integer", "minimum": 0}})
_READ_CURSOR = _object({"offset": {"type": "integer", "minimum": 0}})
_SEARCH_CURSOR = _object(
    {
        "query_id": _STRING,
        "file": {"type": "integer", "minimum": 0},
        "line": {"type": "integer", "minimum": 1},
    }
)
_FACT = _object({"path": _STRING, "line": {"type": "integer", "minimum": 1}, "fact": _STRING})
_NEGATIVE = _object(
    {
        "query_id": _STRING,
        "kind": {"type": "string", "enum": ["no_match", "absent"]},
        "target": _STRING,
    },
    ["query_id", "kind"],
)
_OPERATIONS = [
    _object({"list": _STRING, "after": _LIST_CURSOR}, ["list"]),
    _object(
        {"read": _STRING, "line": {"type": "integer", "minimum": 1}, "after": _READ_CURSOR},
        ["read"],
    ),
    _object({"search": _STRING, "path": _STRING, "after": _SEARCH_CURSOR}, ["search", "path"]),
    _object(
        {"tree": {"type": "boolean", "enum": [True]}, "under": _STRING, "after": _SEARCH_CURSOR},
        ["tree", "under"],
    ),
    _object(
        {"search_under": _STRING, "under": _STRING, "after": _SEARCH_CURSOR},
        ["search_under", "under"],
    ),
    _object(
        {
            "facts": {"type": "array", "items": _FACT},
            "unknown": {"type": "array", "items": _STRING},
            "negative": {"type": "array", "items": _NEGATIVE},
        },
        ["facts", "unknown"],
    ),
]
DECLARATION = {
    "name": "detail_query",
    "description": (
        "Submit one read-only investigation operation or finish receipt. list lists one folder; "
        "read returns a UTF-8 segment; search locates literal text in one file. tree and search_under "
        "require an explicit under directory (use '.' only when the whole project is intended). "
        "Continue truncated results with their exact after cursor. To finish, provide facts (exact "
        "complete lines already read), negative references to complete query records, and unknown gaps. "
        "An absent target means absent from the stated file inventory, not from excluded paths."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            **{key: value for schema in _OPERATIONS for key, value in schema["properties"].items()},
            "after": {"oneOf": [_LIST_CURSOR, _READ_CURSOR, _SEARCH_CURSOR]},
        },
        "oneOf": _OPERATIONS,
        "additionalProperties": False,
    },
    "strict": False,
}


def _valid(value, schema):
    if "oneOf" in schema and sum(_valid(value, option) for option in schema["oneOf"]) != 1:
        return False
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict) or not set(schema.get("required", ())) <= value.keys():
            return False
        properties = schema["properties"]
        return value.keys() <= properties.keys() and all(
            _valid(item, properties[key]) for key, item in value.items()
        )
    if kind == "array":
        return isinstance(value, list) and all(_valid(item, schema["items"]) for item in value)
    if kind == "string" and not isinstance(value, str):
        return False
    if kind == "integer" and (type(value) is not int or value < schema.get("minimum", value)):
        return False
    if kind == "boolean" and type(value) is not bool:
        return False
    return "enum" not in schema or value in schema["enum"]


def decode(text):
    """Validate the declared schema; diagnostics never retain the reply or parser message."""
    if len(text) > REPLY_CHARS:
        raise WittyFusionError("fusion.detail.protocol")
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise WittyFusionError(
            "fusion.detail.protocol", detail={"line": error.lineno, "column": error.colno}
        ) from None
    except (ValueError, RecursionError):
        raise WittyFusionError("fusion.detail.protocol") from None
    if not _valid(value, DECLARATION["parameters"]):
        raise WittyFusionError("fusion.detail.protocol")
    return value


def _size(value):
    return len(json.dumps(value, ensure_ascii=False))


def _append(result, key, value, sizing=None):
    result[key].append(value)
    if _size({**result, **(sizing or {})}) <= REPLY_CHARS:
        return True
    result[key].pop()
    return False


def _parts(path):
    return () if path == "." else tuple(path.split("/"))


def _inside(path, under):
    path, under = (os.path.normcase(value).replace("\\", "/") for value in (path, under))
    return under == "." or path.startswith(under + "/")


@dataclass
class _Content:
    size: int
    mtime: int
    pages: dict[int, bytes] = field(default_factory=dict)
    lines: list[str] | None = None
    reason: str = ""

    def data(self, stream, offset, length):
        pieces = []
        end = min(offset + length, self.size)
        while offset < end:
            page, within = divmod(offset, READ_BYTES)
            if page not in self.pages:
                stream.seek(page * READ_BYTES)
                self.pages[page] = stream.read(READ_BYTES)
            part = self.pages[page][within : within + end - offset]
            if not part:
                break
            pieces.append(part)
            offset += len(part)
        return b"".join(pieces)

    def searchable(self, stream):
        if self.size > MAX_GREP_FILE_BYTES:
            return [], "too_large"
        if self.lines is None and not self.reason:
            raw = self.data(stream, 0, self.size)
            try:
                if b"\0" in raw:
                    self.reason = "nul"
                else:
                    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
                    self.lines = text.split("\n")
                    if self.lines[-1] == "":
                        self.lines.pop()
            except UnicodeDecodeError:
                self.reason = "non_utf8"
        return self.lines or [], self.reason


class DetailQuery:
    """The turn owns inventory/content caches; each question owns its proof ledger."""

    def __init__(self, root, protected=()):
        self.root = Path(root)
        self.protected = tuple(protected)
        self._inventory = None
        self._inventory_errors = set()
        self._contents = {}

    @contextmanager
    def _file(self, path):
        with os.fdopen(
            open_local(self.root, _parts(path), protected=self.protected), "rb"
        ) as stream:
            info = os.fstat(stream.fileno())
            content = self._contents.get(path)
            if content is None or (content.size, content.mtime) != (info.st_size, info.st_mtime_ns):
                content = self._contents[path] = _Content(info.st_size, info.st_mtime_ns)
            yield content, stream

    def execute(self, reply, ledger):
        if not _valid(reply, DECLARATION["parameters"]) or "facts" in reply:
            raise WittyFusionError("fusion.detail.protocol")
        if "list" in reply:
            names = list_local(self.root, _parts(reply["list"]), protected=self.protected)
            start = reply.get("after", {}).get("file", 0)
            result = {"entries": [], "truncated": False, "after": None}
            for index in range(start, len(names)):
                result.update(truncated=True, after={"file": index})
                if not _append(result, "entries", names[index], {"after": {"file": len(names)}}):
                    return result
            result.update(truncated=False, after=None)
            return result
        if "read" in reply:
            return self._read(reply, ledger)
        return self._locate(reply, ledger)

    def _read(self, reply, ledger):
        path = reply["read"]
        with self._file(path) as (content, stream):
            offset = reply.get("after", {}).get("offset", 0)
            wanted = reply.get("line", 1)
            # Find line-based starts without loading an unbounded line into memory.
            seen, previous_cr = 1, False
            for start in range(0, content.size, READ_BYTES):
                if offset or wanted == 1:
                    break
                block = content.data(stream, start, READ_BYTES)
                for match in re.finditer(rb"\r\n|\r|\n", block):
                    if previous_cr and match.start() == 0 and match.group() == b"\n":
                        continue
                    seen += 1
                    if seen == wanted:
                        offset = start + match.end()
                        if match.group() == b"\r" and content.data(stream, offset, 1) == b"\n":
                            offset += 1
                        break
                previous_cr = block.endswith(b"\r")
            if wanted > seen and not offset:
                offset = content.size
            raw = content.data(stream, offset, READ_BYTES)
            if b"\0" in raw:
                return {"path": path, "skipped": "nul"}
            decoder = codecs.getincrementaldecoder("utf-8-sig" if offset == 0 else "utf-8")()
            try:
                text = decoder.decode(raw, final=offset + len(raw) >= content.size)
            except UnicodeDecodeError:
                return {"path": path, "skipped": "non_utf8"}
            if offset + len(raw) < content.size and text.endswith("\r"):
                text = text[:-1]
            prefix_line, previous_cr = 1, False
            for start in range(0, offset, READ_BYTES):
                block = content.data(stream, start, min(READ_BYTES, offset - start))
                prefix_line += block.count(b"\n") + block.count(b"\r") - block.count(b"\r\n")
                if previous_cr and block.startswith(b"\n"):
                    prefix_line -= 1
                previous_cr = block.endswith(b"\r")
            partial = offset > 0 and content.data(stream, offset - 1, 1) not in (b"\r", b"\n")
            result = {"path": path, "lines": [], "truncated": False, "after": None}
            consumed = 3 if offset == 0 and raw.startswith(codecs.BOM_UTF8) else 0
            for line in re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", text)[:-1]:
                complete = not partial and (
                    line.endswith(("\n", "\r"))
                    or offset + consumed + len(line.encode("utf-8")) >= content.size
                )
                row = {"line": prefix_line, "text": line.rstrip("\r\n"), "partial": not complete}
                result.update(
                    truncated=True, after={"offset": offset + consumed + len(line.encode("utf-8"))}
                )
                if not _append(result, "lines", row):
                    # Long lines are readable in fragments, but fragments never become line citations.
                    low, high = 0, len(line)
                    while low < high:
                        middle = (low + high + 1) // 2
                        probe = {**row, "text": line[:middle], "partial": True}
                        if (
                            _size(
                                {
                                    **result,
                                    "after": {
                                        "offset": offset
                                        + consumed
                                        + len(line[:middle].encode("utf-8"))
                                    },
                                    "lines": [*result["lines"], probe],
                                }
                            )
                            <= REPLY_CHARS
                        ):
                            low = middle
                        else:
                            high = middle - 1
                    if low:
                        result["lines"].append({**row, "text": line[:low], "partial": True})
                        consumed += len(line[:low].encode("utf-8"))
                    break
                if complete:
                    ledger.record(path, prefix_line, row["text"])
                consumed += len(line.encode("utf-8"))
                prefix_line += 1
                partial = False
            next_offset = offset + consumed
            result.update(
                truncated=next_offset < content.size,
                after={"offset": next_offset} if next_offset < content.size else None,
            )
            return result

    def _locate(self, reply, ledger):
        single = "search" in reply
        tree = "tree" in reply
        under = reply["path"] if single else reply["under"]
        needle = reply.get("search", reply.get("search_under", ""))
        operation = "search" if single else "tree" if tree else "search_under"
        if single:
            names = [under]
        else:
            # Validate the explicit scope through the same no-follow directory reader.
            list_local(self.root, _parts(under), protected=self.protected, check_only=True)
            if self._inventory is None:
                self._inventory = project_files(
                    self.root, protected=self.protected, on_error=self._inventory_errors.add
                )
            names = [name for name in self._inventory if _inside(name, under)]
        cursor = reply.get("after", {})
        previous = ledger.coverage(cursor.get("query_id")) if cursor else None
        if cursor and (
            previous is None
            or previous["after"] != cursor
            or (previous["operation"], previous["under"], previous["text"])
            != (operation, under, needle)
        ):
            raise WittyFusionError("fusion.detail.protocol")
        file_index, line_start = cursor.get("file", 0), cursor.get("line", 1)
        covered = previous["covered_files"] if previous else 0
        searched = previous["searched_files"] if previous else 0
        matches = previous["matches"] if previous else 0
        skipped = list(previous["skipped"]) if previous else []
        searched_paths = set(previous["searched_paths"]) if previous else set()
        unavailable = set(previous["unavailable_subdirs"]) if previous else set()
        unavailable.update(
            under if _inside(under, name) else name
            for name in self._inventory_errors
            if name == under or _inside(name, under) or _inside(under, name)
        )
        result = {
            "query_id": ledger.next_query_id(),
            "under": under,
            "files" if tree else "matching_lines" if single else "matches": [],
            "skipped": [],
            "inventory_files": len(names),
            "covered_files": covered,
            "searched_files": searched,
            "truncated": True,
            "after": {"query_id": ledger.next_query_id(), "file": file_index, "line": line_start},
            "uncovered_subdirs": [under],
        }
        sizing = {
            "covered_files": len(names),
            "searched_files": len(names),
            "after": {
                "query_id": result["query_id"],
                "file": len(names),
                "line": MAX_GREP_FILE_BYTES + 1,
            },
        }
        for index in range(file_index, len(names)):
            name = names[index]
            result["after"] = {"query_id": result["query_id"], "file": index, "line": line_start}
            if tree:
                if not _append(result, "files", name, sizing):
                    break
            else:
                try:
                    with self._file(name) as (content, stream):
                        lines, reason = content.searchable(stream)
                except OSError:
                    lines, reason = [], "unavailable"
                if reason:
                    item = {"path": name, "reason": reason}
                    if not _append(result, "skipped", item, sizing):
                        break
                    skipped.append(item)
                    if reason == "unavailable":
                        unavailable.add(str(Path(name).parent).replace("\\", "/"))
                else:
                    if name not in searched_paths:
                        searched_paths.add(name)
                        searched += 1
                        matches += sum(needle in text for text in lines)
                    for line in range(line_start, len(lines) + 1):
                        if needle not in lines[line - 1]:
                            continue
                        item = line if single else {"path": name, "line": line}
                        result["after"]["line"] = line
                        if not _append(
                            result, "matching_lines" if single else "matches", item, sizing
                        ):
                            break
                    else:
                        line = None
                    if line is not None:
                        break
            covered += 1
            line_start = 1
            result["covered_files"], result["searched_files"] = covered, searched
        else:
            result.update(truncated=False, after=None)
        result["searched_files"] = searched
        remaining = names[result["after"]["file"] :] if result["after"] is not None else []
        dirs = sorted(
            unavailable | {str(Path(name).parent).replace("\\", "/") for name in remaining}
        )
        result["uncovered_subdirs"] = (
            dirs if _size({**result, "uncovered_subdirs": dirs}) <= REPLY_CHARS else [under]
        )
        ledger.record_coverage(
            {
                **{
                    key: result[key]
                    for key in (
                        "query_id",
                        "under",
                        "inventory_files",
                        "covered_files",
                        "searched_files",
                        "truncated",
                        "after",
                        "uncovered_subdirs",
                    )
                },
                "operation": operation,
                "text": needle,
                "skipped": skipped,
                "matches": matches,
                "complete": not result["truncated"] and not result["uncovered_subdirs"],
                "searched_paths": sorted(searched_paths),
                "unavailable_subdirs": sorted(unavailable),
                "paths": names if tree else [],
                "scope": "project_file_inventory" if not single else "named_file",
            }
        )
        return result
