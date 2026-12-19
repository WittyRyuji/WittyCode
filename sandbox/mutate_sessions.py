"""Mutation checks for archiving and renaming conversations, the last project, and the Droid sessions nobody wrote to
(desktop session rows, sidebar, settings and the Factory index).

    python sandbox/mutate_sessions.py            run every mutant
    python sandbox/mutate_sessions.py --check    only check that every pattern is found exactly once
    python sandbox/mutate_sessions.py 3 7        run just these mutants
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
ROWS = ROOT / "desktop/ui/session/rows.py"
SIDEBAR = ROOT / "desktop/sidebar.py"
SETTINGS = ROOT / "desktop/setting/profile.py"
PREFS = ROOT / "desktop/setting/preferences.py"
PROJECT = ROOT / "desktop/ui/panel/project_panel.py"
FACTORY = ROOT / "core/provider/factory/engine.py"
TABS = ROOT / "desktop/ui/session/tabs.py"
LISTING = ROOT / "desktop/ui/sidebar/listings.py"

TESTS = {
    **dict.fromkeys((ROWS, SIDEBAR, PREFS, TABS, PROJECT, LISTING, FACTORY), ["tests/test_desktop_app.py"]),
    SETTINGS: ["tests/test_settings.py"],
}

M = [
    # ---- what the lists show
    ("rows: an archived session is still listed", SIDEBAR, '                or saved.id in self.settings.archived_sessions\n', ''),
    ("rows: an archived session is still in the page's map of saved rows", SIDEBAR, '                if stamp is None:\n                    sessions[saved.id]', '                if True:\n                    sessions[saved.id]'),
    ("rows: the archived list is not newest-archived first", SIDEBAR, 'sorted(archived, key=lambda pair: pair[0], reverse=True)', 'sorted(archived, key=lambda pair: pair[0])'),
    ("rows: the archived list holds a session that is not archived", SIDEBAR, '                else:\n                    archived.append((stamp, row))', '                archived.append((stamp or 0, row))'),
    ("rows: the name given here is not shown on a saved row", SIDEBAR, 'self.settings.session_titles.get(saved.id)\n            or self.settings.session_auto_titles', 'self.settings.session_auto_titles'),
    ("rows: the name given here is not shown on an open conversation", ROWS, 'self._settings.session_titles.get(row)\n            or tab.first_title.draft', 'tab.first_title.draft'),
    ("rows: a Droid session nobody wrote to is listed", FACTORY, 'if controller.session_id and controller.history_ready and controller.history_loaded:', 'if controller.session_id and controller.history_loaded:'),
    ("rows: a session without a count is hidden", LISTING, '                    else:\n                        if engine == "devin":', '                    else:\n                        if engine == "factory" and not item.message_count:\n                            continue\n                        if engine == "devin":'),
    ("init: a reloaded page is not told what is archived", SIDEBAR, '"archived": [\n                row for _, row in sorted(archived, key=lambda pair: pair[0], reverse=True)\n            ],', '"archived": [],'),
    # ---- archive
    ("archive: a running conversation is archived", ROWS, '            if tab.controller.busy:\n                raise AppError("app.archive.running")', '            if False:\n                raise AppError("app.archive.running")'),
    ("archive: an empty conversation is archived", ROWS, '            if not tab.in_history or not row:\n                raise AppError("app.archive.empty")', '            if False:\n                raise AppError("app.archive.empty")'),
    ("archive: the conversation stays open", ROWS, '        if tab is not None:\n            await self._close(tab)\n', ''),
    ("archive: the time is not in ms", ROWS, 'self._preferences.archive_row(row, int(time.time() * 1000))', 'self._preferences.archive_row(row, int(time.time()))'),
    ("archive: what was said counts for nothing", ROWS, 'if not tab.in_history or not row:', 'if not self._sidebar.has_saved(row) or not row:'),
    ("archive: only what was said counts", TABS, 'tab.in_history = saved is not None', 'tab.in_history = bool(tab.controller.transcript.turns)'),
    ("archive: a conversation without an id of its own has content", ROWS, 'if not tab.in_history or not row:', 'if not tab.in_history:'),
    ("unarchive: one that is not archived answers ok", PREFS, '            if row not in archived:\n                return False', '            if row not in archived:\n                return True'),
    ("unarchive: it is not taken out", PREFS, '            del archived[row]', '            pass'),
    ("archive: an id nobody knows is taken", ROWS, '            tab is None\n            and not self._sidebar.has_saved(row)', '            False\n            and not self._sidebar.has_saved(row)'),
    ("archive: an id that is not text is taken", ROWS, '        if not isinstance(ident, str) or not ident:\n            raise AppError("session.missing")', '        if False:\n            raise AppError("session.missing")'),
    # ---- rename
    ("rename: a name that is not text is taken", ROWS, '        if not isinstance(title, str):\n            raise AppError("app.rename.invalid")', '        if False:\n            raise AppError("app.rename.invalid")'),
    ("rename: an empty conversation is named", ROWS, '        if tab is not None and (not tab.in_history or not row):\n            raise AppError("app.rename.empty")', '        if False:\n            raise AppError("app.rename.empty")'),
    ("rename: the spaces are kept", ROWS, 'name = " ".join(title.split())[:MAX_SESSION_TITLE]', "name = title.strip()[:MAX_SESSION_TITLE]"),
    ("rename: the name has no length limit", ROWS, 'name = " ".join(title.split())[:MAX_SESSION_TITLE]', 'name = " ".join(title.split())'),
    ("rename: an empty name does not give the engine's title back", PREFS, '            names.pop(row, None)', '            pass'),
    ("rename: an open conversation keeps showing the old name", ROWS, '        if tab is not None:\n            self._changed(tab)\n        self._sidebar.publish()', '        self._sidebar.publish()'),
    ("rename: the answer is not the name kept", ROWS, '        return {"ok": True, "title": name}', '        return {"ok": True, "title": title}'),
    # ---- the project a window starts in
    ("last project: it is not remembered", PROJECT, '        if self._workspace.remember(folder):', '        if False:'),
    ("last project: the page is not told", PREFS, '"lastProject": self._recent(),', '"lastProject": "",'),
    # ---- the settings file
    ("settings: a true is an archive time", SETTINGS, '                and not isinstance(stamp, bool)\n                and stamp >= 0\n                and len(archived) < MAX_REMEMBERED_SESSIONS\n', '                and stamp >= 0\n                and len(archived) < MAX_REMEMBERED_SESSIONS\n'),
    ("settings: a negative archive time is kept", SETTINGS, '                and stamp >= 0\n                and len(archived) < MAX_REMEMBERED_SESSIONS\n', '                and len(archived) < MAX_REMEMBERED_SESSIONS\n'),
    ("settings: there is no limit to the archived ones", SETTINGS, '                and len(archived) < MAX_REMEMBERED_SESSIONS\n', ''),
    ("settings: a name made of blanks is kept", SETTINGS, '                and name.strip()\n                and len(titles)', '                and len(titles)'),
    ("settings: a name is not tidied", SETTINGS, 'titles[key] = " ".join(name.split())[:MAX_SESSION_TITLE]', "titles[key] = name"),
    ("settings: a name has no limit", SETTINGS, 'titles[key] = " ".join(name.split())[:MAX_SESSION_TITLE]', 'titles[key] = " ".join(name.split())'),
    ("settings: the last project is not read", SETTINGS, '        last_project=text("last_project"),', '        last_project="",'),
    ("settings: the archived ones are not read", SETTINGS, "        archived_sessions=archived,", "        archived_sessions={},"),
    ("settings: the names are not read", SETTINGS, "        session_titles=titles,", "        session_titles={},"),
]

args = sys.argv[1:]
check_only = "--check" in args
only = {int(a) for a in args if a.isdigit()}  # (numbers: run just those mutants)
survivors = []
for number, (name, path, old, new) in enumerate(M, 1):
    if only and number not in only:
        continue
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        print(f"[{number}] {name}: PATTERN FOUND {text.count(old)} TIMES", flush=True)
        survivors.append(name)
        continue
    if check_only:
        continue
    path.write_text(text.replace(old, new), encoding="utf-8")
    started = time.time()
    try:
        done = subprocess.run(
            [PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS[path]], cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
        caught = done.returncode != 0
        tail = (done.stdout.strip().splitlines() or ["?"])[-1]
    except subprocess.TimeoutExpired:
        caught, tail = True, "timeout (hangs: caught)"
    finally:
        path.write_text(text, encoding="utf-8")
    print(f"[{number}] {'caught  ' if caught else 'SURVIVED'} {name}  ({time.time() - started:.0f}s) {tail if not caught or 'error' in tail.lower() else ''}", flush=True)
    if not caught:
        survivors.append(name)

print(f"\n{len(M) - len(survivors)} of {len(M)} caught" if not check_only else f"{len(M) - len(survivors)} of {len(M)} patterns found once")
for name in survivors:
    print("  survivor:", name)
sys.exit(1 if survivors else 0)
