# --------------------------------------------------------------------------
# Info      :   Render the target layout, per-file calls and categories into one review HTML.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-10
# Guide     :   python dev-tool/architecture/build.py [--out DIR]; reads target.py and the Git tree.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Project every tracked source file onto the target layout and write a standalone review page.

Calls are module imports with the names they bring in. A split file sends each imported name to the
part that owns it. Imports are projected, not rewritten: an edge that breaks a layer rule after the
move is listed as a call the migration must change.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import runpy
import subprocess
from collections import defaultdict
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGET = runpy.run_path(str(HERE / "target.py"))
GROUPS: dict[str, tuple[str, str]] = TARGET["GROUPS"]
CHANGES: list[dict] = TARGET["CHANGES"]
NEUTRAL = {
    f"core/provider/{n}.py"
    for n in ("__init__", "contracts", "model", "inference", "errors", "sources", "discovery")
}
BACKENDS = ("chatgpt", "api", "grok", "devin", "factory", "antigravity")
PROTOCOLS = ("common", "acp")
FACADE = ("core/fusion/__init__.py", "core/fusion/errors.py")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8")


def tracked() -> list[str]:
    paths = []
    for p in git("ls-files", "--", "core", "desktop", "workspace").splitlines():
        parts = p.split("/")
        if any(part in ("node_modules", "ui_dist", "__pycache__") for part in parts):
            continue
        if p.startswith(("desktop/frontend/", "desktop/asset/")):
            continue
        if p.endswith(".py") or (
            p.startswith("desktop/ui/") and len(parts) == 3 and p.endswith(".ts")
        ):
            paths.append(p)
    return sorted(paths)


def header(text: str, path: str) -> str:
    m = re.search(r"^# Info\s*:\s*(.+)$", text, re.M)
    if m:
        return m.group(1).strip()
    if path.endswith(".py"):
        try:
            doc = ast.get_docstring(ast.parse(text)) or ""
        except SyntaxError:
            doc = ""
        return doc.strip().splitlines()[0] if doc.strip() else ""
    m = re.search(r"^\s*(?://|/\*\*?)\s*(.+?)(?:\*/)?$", text, re.M)
    return m.group(1).strip() if m else ""


def module_of(path: str) -> str:
    mod = path[:-3].replace("/", ".")
    return mod[: -len(".__init__")] if mod.endswith(".__init__") else mod


def py_imports(path: str, text: str, modules: dict[str, str]) -> list[tuple[str, list[str]]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    own = module_of(path)
    package = own if path.endswith("__init__.py") else own.rpartition(".")[0]
    found: dict[str, set[str]] = defaultdict(set)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                while name and name not in modules:
                    name = name.rpartition(".")[0]
                if name:
                    found[modules[name]].add("*")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                if node.level > 1:
                    base = base[: len(base) - (node.level - 1)]
                mod = ".".join([*base, node.module] if node.module else base)
            else:
                mod = node.module or ""
            for alias in node.names:
                sub = f"{mod}.{alias.name}"
                if sub in modules:
                    found[modules[sub]].add("*")
                elif mod in modules:
                    found[modules[mod]].add(alias.name)
    return [(k, sorted(v)) for k, v in found.items() if k != path]


def ts_imports(path: str, text: str, files: set[str]) -> list[tuple[str, list[str]]]:
    out = []
    folder = PurePosixPath(path).parent
    for m in re.finditer(r"""from\s+["'](\.{1,2}/[^"']+)["']""", text):
        parts: list[str] = []
        for part in PurePosixPath(folder, m.group(1)).parts:
            if part == "..":
                parts.pop()
            elif part != ".":
                parts.append(part)
        cand = "/".join(parts)
        for c in (cand, cand + ".ts", re.sub(r"\.js$", ".ts", cand)):
            if c in files:
                out.append((c, ["*"]))
                break
    return out


def category(target: str) -> tuple[str, str]:
    folder = str(PurePosixPath(target).parent)
    while folder not in GROUPS and "/" in folder:
        folder = folder.rpartition("/")[0]
    return GROUPS.get(folder, (folder, ""))


def rules(a: str, b: str, deleted_dep: bool) -> list[str]:
    flags = []
    if deleted_dep:
        flags.append("依赖的文件被删除，调用要改写")
    if a.startswith("core/") and b.startswith("desktop/"):
        flags.append("core 依赖 desktop")
    if a.startswith("core/fusion/") and b.startswith("core/provider/") and b not in NEUTRAL:
        flags.append("L1 Fusion 直连 provider 后端或协议件")
    if (
        a.startswith(("core/session/", "desktop/"))
        and b.startswith("core/fusion/")
        and b not in FACADE
    ):
        flags.append("L2 绕过 Fusion 门面")
    pa, pb = a.split("/"), b.split("/")
    if len(pa) > 3 and len(pb) > 3 and pa[:2] == ["core", "provider"] == pb[:2]:
        if pa[2] in BACKENDS and pb[2] in BACKENDS and pa[2] != pb[2]:
            flags.append("L3 后端之间互相依赖")
        if pa[2] in PROTOCOLS and pb[2] in BACKENDS:
            flags.append("L4 协议件依赖后端")
    return flags


def folder_of(path: str) -> str:
    return str(PurePosixPath(path).parent)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "outputs" / "architecture" / "target-architecture"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    head = git("rev-parse", "--short", "HEAD").strip()

    files = tracked()
    fileset = set(files)
    texts = {p: (ROOT / p).read_text(encoding="utf-8", errors="replace") for p in files}
    modules = {module_of(p): p for p in files if p.endswith(".py")}

    by_src: dict[str, dict] = {}
    problems: list[str] = []
    for ch in CHANGES:
        src = ch["src"]
        if src is None:
            continue
        if src not in fileset:
            problems.append(f"清单里的源文件不存在：{src}")
        elif src in by_src:
            problems.append(f"源文件在清单里出现两次：{src}")
        else:
            by_src[src] = ch

    def where(src: str) -> str:
        ch = by_src.get(src)
        return ch["dst"] if ch else src

    def owner(dep: str, name: str) -> str:
        ch = by_src.get(dep)
        if ch:
            for part, names in ch["parts"].items():
                if name in names:
                    return part
        return where(dep)

    nodes: dict[str, dict] = {}

    def node(path: str) -> dict:
        if path not in nodes:
            label, about = category(path)
            nodes[path] = {
                "path": path,
                "category": label,
                "categoryAbout": about,
                "actions": [],
                "sources": [],
                "why": [],
                "lines": 0,
                "deleted": False,
                "out": {},
                "in": {},
            }
        return nodes[path]

    def note(n: dict, action: str, why: str) -> None:
        if action not in n["actions"]:
            n["actions"].append(action)
        if why and why not in n["why"]:
            n["why"].append(why)

    for p in files:
        ch = by_src.get(p)
        action = ch["action"] if ch else "保留"
        why = ch["why"] if ch else ""
        lines = texts[p].count("\n") + 1
        source = {"path": p, "lines": lines, "about": header(texts[p], p), "action": action}
        if action == "删除":
            n = node(p)
            n["deleted"] = True
            n["sources"].append(source)
            n["lines"] = lines
            note(n, "删除", why)
            note(n, "删除", f"由 {ch['dst']} 取代")
            continue
        n = node(where(p))
        n["sources"].append(source)
        n["lines"] += lines
        note(n, action, why)
        for part in ch["parts"] if ch else {}:
            pn = node(part)
            pn["sources"].append({**source, "lines": 0, "action": "拆分（部分）"})
            note(pn, "拆分（部分）", why)
    for ch in CHANGES:
        if ch["action"] == "新增":
            note(node(ch["dst"]), "新增", ch["why"])

    deleted_src = {p for p, ch in by_src.items() if ch["action"] == "删除"}
    agg: dict[tuple[str, str], dict] = {}
    for p in files:
        if p in deleted_src:
            continue
        a = where(p)
        imports = (
            py_imports(p, texts[p], modules)
            if p.endswith(".py")
            else ts_imports(p, texts[p], fileset)
        )
        for dep, names in imports:
            targets: dict[str, set[str]] = defaultdict(set)
            for name in names:
                targets[owner(dep, name)].add(name)
            for b, ns in targets.items():
                if b == a:
                    continue
                e = agg.setdefault((a, b), {"names": set(), "deleted": False})
                e["names"].update(ns)
                e["deleted"] |= dep in deleted_src
    violations: dict[str, list] = defaultdict(list)
    for (a, b), e in agg.items():
        flags = rules(a, b, e["deleted"])
        names = sorted(e["names"])
        node(a)["out"][b] = {"to": b, "names": names, "flags": flags}
        node(b)["in"][a] = {"to": a, "names": names, "flags": flags}
        for f in flags:
            violations[f].append({"from": a, "to": b, "names": names})

    pkg_edges: dict[str, set[str]] = defaultdict(set)
    for a, b in agg:
        if folder_of(a) != folder_of(b) and a.startswith(("core/fusion/", "core/session/")):
            pkg_edges[folder_of(a)].add(folder_of(b))
    cycles = sorted(
        {
            tuple(sorted((x, y)))
            for x, ys in pkg_edges.items()
            for y in ys
            if x in pkg_edges.get(y, ())
        }
    )
    file_cycles = sorted({tuple(sorted((a, b))) for (a, b) in agg if (b, a) in agg})

    before: dict[str, int] = defaultdict(int)
    after: dict[str, int] = defaultdict(int)
    for p in files:
        before[folder_of(p)] += 1
    for path, n in nodes.items():
        if not n["deleted"] and path.endswith((".py", ".ts")):
            after[folder_of(path)] += 1
    leftovers = {
        d: sorted(PurePosixPath(p).name for p in files if folder_of(p) == d and p not in by_src)
        for d in ("core/fusion", "core/provider", "core/session", "desktop/ui")
    }

    for n in nodes.values():
        n["out"] = sorted(n["out"].values(), key=lambda x: x["to"])
        n["in"] = sorted(n["in"].values(), key=lambda x: x["to"])
    counts: dict[str, int] = defaultdict(int)
    for c in CHANGES:
        counts[c["action"]] += 1
    data = {
        "head": head,
        "groups": {k: {"category": v[0], "about": v[1]} for k, v in GROUPS.items()},
        "nodes": sorted(nodes.values(), key=lambda n: n["path"]),
        "changes": CHANGES,
        "counts": counts,
        "violations": {
            k: sorted(v, key=lambda x: (x["from"], x["to"])) for k, v in violations.items()
        },
        "cycles": [list(c) for c in cycles],
        "fileCycles": [list(c) for c in file_cycles],
        "flat": [
            {"dir": d, "before": before.get(d, 0), "after": after.get(d, 0)}
            for d in sorted({*before, *after})
        ],
        "leftovers": leftovers,
        "problems": problems,
        "sourceFiles": len(files),
    }
    (out / "target.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    page = (HERE / "template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    assert page.count("@@DATA@@") == 1
    (out / "WittyCode_Target_Architecture.html").write_text(
        page.replace("@@DATA@@", payload), encoding="utf-8"
    )
    print(
        f"head {head}: {len(files)} source files, {len(nodes)} target nodes, {len(agg)} call edges"
    )
    print("changes:", dict(counts))
    print("violations:", {k: len(v) for k, v in violations.items()})
    print("package cycles:", len(cycles), "| file cycles:", len(file_cycles))
    print("files left in place:", leftovers)
    if problems:
        print("PROBLEMS:", *problems, sep="\n  ")


if __name__ == "__main__":
    main()
