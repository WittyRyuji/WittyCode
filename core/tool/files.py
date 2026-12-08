# --------------------------------------------------------------------------
# Info      :   Declare and register the built-in filesystem tools. Execution still needs Harness authorization.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Declare and register the built-in filesystem tools. Execution still needs Harness authorization."""

from __future__ import annotations

from core.tool.file_glob import MAX_GLOB_RESULTS, glob
from core.tool.file_read import MAX_LIST_ENTRIES, list_dir, read_file
from core.tool.file_search import grep
from core.tool.file_write import create_file, edit_file
from core.tool.registry import (
    ToolRegistry,
    ToolSpec,
    passthrough_input,
)

_PATH_NOTE = "Absolute, or relative to the project folder."

READ_FILE = ToolSpec(
    name="read_file",
    description=(
        "Read numbered text (`{line number}<TAB>{text}`). "
        f"{_PATH_NOTE} Use offset/limit to page through text (default 2000 lines; 2000 characters per line). "
        "Reads UTF-8, GB18030 and UTF-16 with BOM; confirm guessed encodings before editing. "
        "Vision models can read PNG, JPEG, GIF and WebP (up to 5 MB and 8000 px per side); text options do not apply. "
        "Other binaries are refused. Text over 5 MB requires offset/limit. Use list_dir for folders."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": f"File to read. {_PATH_NOTE}"},
            "offset": {
                "type": "integer",
                "minimum": 1,
                "description": "1-based line number to start at (default 1).",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "description": "Maximum number of lines to return (default 2000).",
            },
            "encoding": {
                "type": "string",
                "enum": ["utf-8", "gb18030", "big5", "shift_jis", "cp1252"],
                "description": "Explicit legacy encoding when automatic detection is ambiguous; required before editing a guessed encoding.",
            },
        },
        "required": ["file_path"],
    },
    ui_name="Read",
    kind="read",
)

LIST_DIR = ToolSpec(
    name="list_dir",
    description=(
        "List the entries of one folder (not recursive): folders first with a trailing `/`, then files with their sizes. "
        f"Shows at most {MAX_LIST_ENTRIES} entries and hides nothing else. {_PATH_NOTE} To search by name use glob."
    ),
    parameters={
        "type": "object",
        "properties": {
            "directory_path": {"type": "string", "description": f"Folder to list. {_PATH_NOTE}"}
        },
        "required": ["directory_path"],
    },
    ui_name="LS",
    kind="read",
)

GLOB = ToolSpec(
    name="glob",
    description=(
        "Find files and folders by glob pattern, e.g. `src/**/*.py` or `*.{ts,tsx}`: `*` and `?` match within one path "
        "segment, `**` matches any number of folders, braces list alternatives. Patterns are relative to `folder` "
        f"(default: the project folder). Returns paths relative to that folder, newest first, at most {MAX_GLOB_RESULTS}. "
        "Skips .git, node_modules, __pycache__, .venv, venv, .mypy_cache, .pytest_cache, dist and build unless the "
        "pattern names them."
    ),
    parameters={
        "type": "object",
        "properties": {
            "patterns": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "One or more glob patterns.",
            },
            "folder": {
                "type": "string",
                "description": f"Folder to search in (default: the project folder). {_PATH_NOTE}",
            },
        },
        "required": ["patterns"],
    },
    ui_name="Glob",
    kind="read",
)

GREP = ToolSpec(
    name="grep",
    description=(
        "Search file contents line by line with a Python regular expression (`re` syntax). `path` is a file or folder "
        "(default: the project folder); `glob_pattern` limits which files are searched, e.g. `*.py` or `src/**/*.ts`. "
        "output_mode `file_paths` (default) lists the files that match; `content` prints `path:line:text` "
        "(context lines as `path-line-text`, groups separated by `--`). Skips binary files, files over 2 MB and the "
        "folders glob skips. Output is limited to head_limit lines (default 250). Paths are relative to the project folder."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression to search for."},
            "path": {
                "type": "string",
                "description": f"File or folder to search (default: the project folder). {_PATH_NOTE}",
            },
            "glob_pattern": {
                "type": "string",
                "description": "Only search files whose path matches this glob.",
            },
            "case_insensitive": {"type": "boolean", "description": "Ignore case (default false)."},
            "output_mode": {
                "type": "string",
                "enum": ["file_paths", "content"],
                "description": "What to return (default file_paths).",
            },
            "context": {
                "type": "integer",
                "minimum": 0,
                "maximum": 20,
                "description": "Lines of context around each match in content mode (default 0).",
            },
            "head_limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5000,
                "description": "Maximum files (file_paths) or lines (content) to return (default 250).",
            },
        },
        "required": ["pattern"],
    },
    ui_name="Grep",
    kind="read",
)

CREATE_FILE = ToolSpec(
    name="create_file",
    description=(
        "Create a file with the given content. Replacing an existing file requires read_file in this conversation and "
        "refuses a file changed since that read; its encoding, BOM and line endings are preserved. Missing parent folders "
        "are created. New files use UTF-8 without BOM and the given line endings. To change part of a file use edit_file."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": f"File to write. {_PATH_NOTE}"},
            "content": {"type": "string", "description": "The complete new content of the file."},
        },
        "required": ["file_path", "content"],
    },
    ui_name="Create",
    kind="edit",
)

EDIT_FILE = ToolSpec(
    name="edit_file",
    description=(
        "Replace text in an existing file. old_str must match the file exactly, including indentation, and must be unique "
        "unless change_all is true; include enough surrounding lines to make it unique. The file's line endings (LF or "
        "CRLF), BOM and encoding are preserved, and old_str/new_str may use plain newlines. Read the file first and copy "
        "the text from the result. On a mismatch the error shows the closest line."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": f"File to edit. {_PATH_NOTE}"},
            "old_str": {"type": "string", "description": "Exact text to replace (not empty)."},
            "new_str": {
                "type": "string",
                "description": "Replacement text (may be empty to delete).",
            },
            "change_all": {
                "type": "boolean",
                "description": "Replace every occurrence instead of requiring a unique one (default false).",
            },
        },
        "required": ["file_path", "old_str", "new_str"],
    },
    ui_name="Edit",
    kind="edit",
)


def register(registry: ToolRegistry) -> None:
    keep = lambda *keys: passthrough_input({key: key for key in keys})  # noqa: E731
    registry.register(READ_FILE, read_file, ui_input=keep("file_path", "offset", "limit"))
    registry.register(LIST_DIR, list_dir, ui_input=keep("directory_path"))
    registry.register(GLOB, glob, ui_input=keep("patterns", "folder"))
    registry.register(
        GREP,
        grep,
        ui_input=keep(
            "pattern",
            "path",
            "glob_pattern",
            "case_insensitive",
            "output_mode",
            "context",
            "head_limit",
        ),
    )
    registry.register(CREATE_FILE, create_file, ui_input=keep("file_path", "content"))
    registry.register(
        EDIT_FILE, edit_file, ui_input=keep("file_path", "old_str", "new_str", "change_all")
    )
