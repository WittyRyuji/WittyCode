"""Mutation checks for the import wizard's application side: the importer, its destinations and the desktop panel.

    python sandbox/mutate_import_bridge.py            run every mutant
    python sandbox/mutate_import_bridge.py --check    only check that every pattern is found exactly once

The importers themselves (reading Claude Code, Codex, Devin and Factory files) have their own script,
``sandbox/mutate_importers.py``.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
BRIDGE = ROOT / "core/importer/workflow.py"
PANEL = ROOT / "desktop/ui/panel/import_panel.py"
NOTES = ROOT / "core/memory/import_target.py"
HISTORY = ROOT / "core/session/record/import_target.py"
ASSEMBLY = ROOT / "desktop/ui/service/memory_wiring.py"
TESTS = ["tests/test_import_bridge.py", "tests/test_app_import.py", "tests/test_app_memory_curate.py", "tests/test_import_destinations.py"]

M = [
    ("notes: the same text the memory holds is shown once per file", BRIDGE, "candidate.digest not in seen", "True"),
    ("notes: the memory's own text is offered again", BRIDGE, "if candidate.digest in have:\n                if (", "if False:\n                if ("),
    ("notes: names collide with the current memory", BRIDGE, "fresh, [(entry.scope, entry.project, entry.title) for entry in existing]", "fresh, []"),
    ("notes: a confirmed note keeps the name the memory would refuse", BRIDGE, "self.notes.add(kept)", "self.notes.add(candidate)"),
    ("notes: a confirmed note says it was written by the user", NOTES, "by=agent(candidate.app)", 'by="user"'),
    ("notes: undo forgets nothing", BRIDGE, "forgotten += self.notes.undo(note_id)", "pass"),
    ("preview: every app is read, ticked or not", BRIDGE,
     "    chosen = tuple(name for name in value if name in APPS)\n    return chosen or APPS", "    return APPS"),
    ("scan: no count of what an app brings", BRIDGE,
     "                entry[\"memories\"] = len(self._read(lambda s: s.memories(), source))", "                entry[\"memories\"] = 0"),
    ("scan: a locked app is not said", BRIDGE,
     "            problem = next(iter(source.report.problems), \"\")\n            if problem:", "            problem = \"\"\n            if problem:"),
    ("sessions: a conversation with no project is saved out of sight", BRIDGE, "            if not info.project:", "            if False:"),
    ("sessions: an imported conversation is not marked as imported", BRIDGE,
     'self.histories is not None and self.histories.contains(info.key)', 'False'),
    ("sessions: the conversation's own settings are not given", HISTORY, 'settings = self._defaults()', 'settings = {}'),
    ("app: the wizard is never there", ASSEMBLY, 'core.import_panel.workflow = ImportWorkflow(', 'ignored = ImportWorkflow('),
    ("app: the imported project is not added to the sidebar", PANEL, 'added = self.workspace.register(folder) is not None or added', 'added = False'),
    ("app: the memory state is not returned with the import", PANEL, 'receipt["row"] = CHATGPT_ROW_PREFIX + receipt["id"]\n        return {**result, **await asyncio.to_thread(self._memory_state)}', 'receipt["row"] = CHATGPT_ROW_PREFIX + receipt["id"]\n        return result'),
    ("app: the sidebar is not read again after an import", PANEL, 'self._reload(folder)', 'pass'),
    ("app: an engine that cannot be asked takes the allowance", ASSEMBLY, 'and extraction.supports(engine)', 'and True'),
]

args = sys.argv[1:]
check_only = "--check" in args
survivors = []
for number, (name, path, old, new) in enumerate(M, 1):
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
        done = subprocess.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS], cwd=ROOT, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        caught = done.returncode != 0
        tail = (done.stdout.strip().splitlines() or ["?"])[-1]
    except subprocess.TimeoutExpired:
        caught, tail = True, "timeout (hangs: caught)"
    finally:
        path.write_text(text, encoding="utf-8")
    print(f"[{number}] {'caught  ' if caught else 'SURVIVED'} {name}  ({time.time() - started:.0f}s) {tail if not caught or 'error' in tail.lower() else ''}",
          flush=True)
    if not caught:
        survivors.append(name)

print(f"\n{len(M) - len(survivors)} of {len(M)} caught" if not check_only else f"{len(M) - len(survivors)} of {len(M)} patterns found once")
for name in survivors:
    print("  survivor:", name)
sys.exit(1 if survivors else 0)
