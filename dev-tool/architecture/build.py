# --------------------------------------------------------------------------
# Info      :   Render the target layout, per-file calls and categories into one review HTML.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-10
# Guide     :   python dev-tool/architecture/build.py [--out DIR]; reads target.py and the Git tree.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compare the plan baseline with the tracked implementation and render a standalone review.

The manifest gives each destination its provenance, not its current line count or imports.
Both review pages use the same snapshot, including destinations outside the product source tree.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import runpy
import subprocess
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHECKS = runpy.run_path(str(HERE / "checks.py"))
TARGET = CHECKS["MANIFEST"]
GROUPS: dict[str, tuple[str, str]] = TARGET["GROUPS"]
CHANGES: list[dict] = TARGET["CHANGES"]
BASELINE = TARGET["BASELINE"]
RULE_NAMES = {
    "L1": "L1 Fusion 直连 provider 后端或协议件",
    "L2": "L2 绕过 Fusion 门面",
    "L3": "L3 后端之间互相依赖",
    "L4": "L4 协议件依赖后端",
    "L7": "core 依赖 desktop",
}


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8")


def product_source(path: str) -> bool:
    if not path.startswith(("core/", "desktop/", "workspace/")):
        return False
    if path.startswith(("desktop/frontend/", "desktop/asset/", "desktop/ui_dist/")):
        return False
    if "node_modules" in path.split("/"):
        return False
    return path.endswith(".py") or (
        path.endswith(".ts") and folder_of(path) in ("desktop/ui", "desktop/ui/host")
    )


def snapshot() -> dict:
    before = git("ls-tree", "-rz", "--name-only", BASELINE, "--", "core", "desktop", "workspace")
    baseline = {p for p in before.split("\0") if product_source(p)}
    destinations = {p for ch in CHANGES for p in (ch["dst"], *ch["parts"])}
    paths = git("ls-files", "-z", "--", "core", "desktop", "workspace", *sorted(destinations))
    texts = {
        p: (ROOT / p).read_text(encoding="utf-8-sig")
        for p in sorted(set(paths.split("\0")))
        if (product_source(p) or p in destinations) and (ROOT / p).is_file()
    }
    return review(texts, baseline, git("rev-parse", "--short", "HEAD").strip())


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
    tree = ast.parse(text, filename=path)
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
    pattern = r"""(?:\{([^{};]*)\}\s*)?from\s+["'](\.{1,2}/[^"']+)["']"""
    for m in re.finditer(pattern, text):
        symbols, relative = m.groups()
        parts: list[str] = []
        for part in PurePosixPath(folder, relative).parts:
            if part == "..":
                parts.pop()
            elif part != ".":
                parts.append(part)
        cand = "/".join(parts)
        for c in (cand, cand + ".ts", re.sub(r"\.js$", ".ts", cand)):
            if c in files:
                names = [
                    item.strip().removeprefix("type ").split(" as ")[0]
                    for item in (symbols or "*").split(",")
                    if item.strip()
                ]
                out.append((c, names))
                break
    return out


def category(target: str) -> tuple[str, str]:
    folder = str(PurePosixPath(target).parent)
    while folder not in GROUPS and "/" in folder:
        folder = folder.rpartition("/")[0]
    return GROUPS.get(folder, (folder, ""))


def folder_of(path: str) -> str:
    return str(PurePosixPath(path).parent)


def review(texts: dict[str, str], baseline: set[str], head: str) -> dict:
    problems: list[str] = []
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

    origins: set[str] = set()
    retired: set[str] = set()
    for ch in CHANGES:
        src, dst = ch["src"], ch["dst"]
        if src:
            if src not in baseline:
                problems.append(f"基线缺少源文件：{src}")
            if src in origins:
                problems.append(f"源文件在清单里出现两次：{src}")
            origins.add(src)
            if src != dst:
                retired.add(src)
                if src in texts:
                    problems.append(f"旧文件仍存在：{src}")
        for path in (dst, *ch["parts"]):
            n = node(path)
            action = ch["action"] if path == dst else "拆分（部分）"
            if action == "删除":
                action = "取代"
            note(n, action, ch["why"])
            if src:
                n["sources"].append(
                    {"path": src, "action": action, "about": ", ".join(ch["parts"].get(path, []))}
                )
    for path in sorted(nodes.keys() - texts.keys()):
        problems.append(f"缺少目标文件：{path}")
    for path, text in texts.items():
        n = node(path)
        n["lines"] = len(text.splitlines())
        n["about"] = header(text, path)
        if not n["actions"]:
            if path in baseline:
                note(n, "保留", "")
                n["sources"].append({"path": path, "action": "保留", "about": ""})
            else:
                note(n, "新增", "")
    # Resolve stale imports to their actual old path, not to the replacement they should use.
    fileset = set(texts) | retired
    # A package can replace a single-file module with the same import name.
    modules = {module_of(p): p for p in (*sorted(retired), *texts) if p.endswith(".py")}
    agg: dict[tuple[str, str], set[str]] = defaultdict(set)
    for p, text in texts.items():
        if p.endswith(".py"):
            imports = py_imports(p, text, modules)
        elif p.endswith(".ts"):
            imports = ts_imports(p, text, fileset)
        else:
            continue
        for dep, names in imports:
            agg[p, dep].update(names)
    violations: dict[str, list] = defaultdict(list)
    for (a, b), imported in agg.items():
        flags = [RULE_NAMES[key] for key in CHECKS["layer_rules"](a, b)]
        if b in retired:
            flags.append("依赖的文件被删除，调用要改写")
            node(b)["deleted"] = b not in texts
        names = sorted(imported)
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

    before = Counter(map(folder_of, baseline))
    after = Counter(folder_of(p) for p in texts if product_source(p))
    leftovers = {
        d: sorted(PurePosixPath(p).name for p in texts if folder_of(p) == d and p in baseline)
        for d in ("core/fusion", "core/provider", "core/session", "desktop/ui")
    }

    for n in nodes.values():
        n["out"] = sorted(n["out"].values(), key=lambda x: x["to"])
        n["in"] = sorted(n["in"].values(), key=lambda x: x["to"])
    return {
        "head": head,
        "baseline": BASELINE,
        "groups": {k: {"category": v[0], "about": v[1]} for k, v in GROUPS.items()},
        "nodes": sorted(nodes.values(), key=lambda n: n["path"]),
        "changes": CHANGES,
        "counts": dict(Counter(c["action"] for c in CHANGES)),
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
        "sourceFiles": sum(after.values()),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "outputs" / "architecture" / "target-architecture"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = snapshot()
    (out / "target.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    page = (HERE / "template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    assert page.count("@@DATA@@") == 1
    (out / "WittyCode_Target_Architecture.html").write_text(
        page.replace("@@DATA@@", payload), encoding="utf-8"
    )
    edges = sum(len(n["out"]) for n in data["nodes"])
    print(
        f"head {data['head']}: {data['sourceFiles']} source files, {len(data['nodes'])} target nodes, {edges} call edges"
    )
    print("changes:", data["counts"])
    print("violations:", {k: len(v) for k, v in data["violations"].items()})
    print("directory pairs:", len(data["cycles"]), "| file pairs:", len(data["fileCycles"]))
    print("files left in place:", data["leftovers"])
    if data["problems"]:
        print("PROBLEMS:", *data["problems"], sep="\n  ")


if __name__ == "__main__":
    main()
