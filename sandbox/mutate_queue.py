"""Mutation checks for changing a waiting message and sending it now (MessageQueue and the composer).

    python sandbox/mutate_queue.py            run every mutant
    python sandbox/mutate_queue.py --check    only check that every pattern is found exactly once
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
QUEUE = ROOT / "core/session/input/messages.py"
COMPOSER = ROOT / "desktop/ui/session/composer.py"
TESTS = ["tests/test_app_follow_up.py"]
E2E = ["tests/test_app_e2e.py", "-k", "looked_at_changed"]

M = [
    ("edit: the words are not trimmed", QUEUE, '        text = raw_text.strip()\n        if not text and not message.attachments:', '        text = raw_text\n        if not text and not message.attachments:'),
    ("edit: an empty message is accepted", QUEUE, '        text = raw_text.strip()\n        if not text and not message.attachments:', '        text = raw_text.strip()\n        if False:'),
    ("edit: the message loses its place", QUEUE, '        self._waiting[position] = replace(message, text=text, raw_text=raw_text)', '        self._waiting.pop(position)\n        self._waiting.append(replace(message, text=text, raw_text=raw_text))'),
    ("edit: the attachments are dropped", QUEUE, '        self._waiting[position] = replace(message, text=text, raw_text=raw_text)', '        self._waiting[position] = replace(message, text=text, raw_text=raw_text, attachments=())'),
    ("edit: the page is not told", COMPOSER, '        if changed:\n            session.dirty = True\n            self._flush()\n        return {"ok": changed}', '        return {"ok": changed}'),
    ("edit: a message that has gone is an error", QUEUE, '        if message is None:\n            return False\n        text = raw_text.strip()', '        if message is None:\n            raise DeliveryRejected("input.queue.id", sent="no")\n        text = raw_text.strip()'),
    ("send now: the message is not taken out of the line", QUEUE, '        index = self.take(item)', '        index = self._waiting.index(item)'),
    ("send now: a refused steer loses the message", QUEUE, '        self.restore(item, position=index)\n', ''),
    ("send now: a refused steer puts it at the end", QUEUE, '        self.restore(item, position=index)', '        self.restore(item, position=len(self._waiting))'),
    ("send now: a turn that ended on the way loses the message", QUEUE, '            self.restore(item, position=0)\n', ''),
    ("send now: a refused steer is not said", COMPOSER, '            self._notice(steer_notice("steer.waiting", receipt.notice))', '            pass'),
    ("send now: a connecting session is not told", COMPOSER, '            self._notice(translate("steer.offline"))', '            pass'),
    ("send now: a gone message is an error", COMPOSER, '        item = session.queue.find(wanted)\n        if item is None:\n            return {"ok": False}', '        item = session.queue.find(wanted)\n        if item is None:\n            raise AppError("input.queue.id")'),
    ("send now: the steer is not tried", QUEUE, '            result = await _steer(send, item.text, item.attachments)', '            result = await _steer(None, item.text, item.attachments)'),
]

args = [a for a in sys.argv[1:]]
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
        done = subprocess.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        if done.returncode == 0:
            done = subprocess.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *E2E], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        caught = done.returncode != 0
        tail = (done.stdout.strip().splitlines() or ["?"])[-1]
    except subprocess.TimeoutExpired:
        caught, tail = True, "timeout (hangs: caught)"
    finally:
        path.write_text(text, encoding="utf-8")
    print(f"[{number}] {'caught  ' if caught else 'SURVIVED'} {name}  ({time.time() - started:.0f}s) {tail if not caught or 'error' in tail.lower() else ''}", flush=True)
    if not caught:
        survivors.append(name)

print()
print("survivors:" if survivors else "all mutants caught")
for name in survivors:
    print("  -", name)
