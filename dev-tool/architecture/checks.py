# --------------------------------------------------------------------------
# Info      :   Check the live source tree against the architecture migration manifest.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Run from check_ci.py; baseline entries describe existing debt, not exemptions for new debt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Architecture checks shared by source tests and packaged-release preflight."""

from __future__ import annotations

import argparse
import ast
import json
import re
import runpy
import subprocess
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANIFEST = runpy.run_path(str(HERE / "target.py"))
CHANGES = MANIFEST["CHANGES"]
ROOTS = ("core", "desktop", "workspace", "tests", "evals", "sandbox", "scripts", "dev-tool")
BACKENDS = ("chatgpt", "api", "grok", "devin", "factory", "antigravity")
NEUTRAL = {"__init__", "contracts", "model", "inference", "errors", "sources", "discovery"}
OLD_ERRORS = {
    "ChatGPTError",
    "RequestNotSent",
    "AuthError",
    "PlanNotEnabled",
    "GrokError",
    "InferenceError",
    "FusionError",
    "DevinError",
    "EngineError",
}
BACKEND_FILES = {
    "chatgpt": {
        "account": "Account",
        "auth": "SignIn",
        "models": "Models",
        "transport": "Transport",
    },
    "api": {"account": "Account", "models": "Models", "transport": "Transport"},
    "grok": {"account": "Account", "auth": "SignIn", "models": "Models", "transport": "Transport"},
    **{
        name: {
            "account": "Account",
            "models": "Models",
            "engine": "Engine",
            "session": "SessionProfile",
            "guarded": "GuardedProfile",
        }
        for name in ("devin", "factory", "antigravity")
    },
}
PREFIXES = {
    "chatgpt": "ChatGPT",
    "api": "Api",
    "grok": "Grok",
    "devin": "Devin",
    "factory": "Factory",
    "antigravity": "Antigravity",
}


def source_files(root: Path) -> list[str]:
    """Read only tracked and nonignored project files, never ignored test runs or histories."""

    result = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *ROOTS],
        cwd=root,
    )
    return sorted(
        {name for name in result.decode("utf-8").split("\0") if name and (root / name).is_file()}
    )


def module_of(path: str) -> str:
    """Translate a Python file path to its import name."""

    name = path.removesuffix(".py").replace("/", ".")
    return name.removesuffix(".__init__")


def imports(path: str, tree: ast.AST, modules: Mapping[str, str]) -> dict[str, str]:
    """Resolve imports to project modules, retaining aliases for private-access checks."""

    own = module_of(path)
    package = own if path.endswith("/__init__.py") else own.rpartition(".")[0]
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    found[alias.asname or alias.name] = modules[alias.name]
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".")
            base = ".".join(parts[: len(parts) - node.level + 1]) if node.level else ""
            name = ".".join(p for p in (base, node.module) if p)
            for alias in node.names:
                sub = f"{name}.{alias.name}"
                target = modules.get(sub) or modules.get(name)
                if target:
                    found[alias.asname or alias.name] = target
    return found


def layer_rules(source: str, target: str) -> list[str]:
    """Implement L1-L4 and L7 against actual imports, not projected target imports."""

    result = []
    if source.startswith("core/") and target.startswith("desktop/"):
        result.append("L7")
    if source.startswith("core/fusion/") and target.startswith("core/provider/"):
        if (
            PurePosixPath(target).parent.as_posix() != "core/provider"
            or PurePosixPath(target).stem not in NEUTRAL
        ):
            result.append("L1")
    if source.startswith(("core/session/", "desktop/")) and target.startswith("core/fusion/"):
        if target not in ("core/fusion/__init__.py", "core/fusion/errors.py"):
            result.append("L2")
    a, b = source.split("/"), target.split("/")
    if len(a) > 3 and len(b) > 3 and a[:2] == b[:2] == ["core", "provider"]:
        if a[2] in BACKENDS and b[2] in BACKENDS and a[2] != b[2]:
            result.append("L3")
        if a[2] in ("acp", "common") and b[2] in BACKENDS:
            result.append("L4")
    return result


def components(graph: Mapping[str, set[str]]) -> list[tuple[str, ...]]:
    """Find all cyclic strongly connected components, including cycles longer than two files."""

    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    active: set[str] = set()
    result = []

    def visit(node: str) -> None:
        """Walk one component with Tarjan's algorithm."""

        index[node] = low[node] = len(index)
        stack.append(node)
        active.add(node)
        for target in sorted(graph.get(node, ())):
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in active:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            group = []
            while True:
                target = stack.pop()
                active.remove(target)
                group.append(target)
                if target == node:
                    break
            if len(group) > 1 or node in graph.get(node, ()):
                result.append(tuple(sorted(group)))

    for node in sorted(graph):
        if node not in index:
            visit(node)
    return sorted(result)


def private_access(node: ast.AST) -> tuple[ast.expr, str] | None:
    """Include writes and literal reflection; an arbitrary computed name needs runtime evidence."""
    if isinstance(node, ast.Attribute):
        receiver, name = node.value, node.attr
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"getattr", "setattr", "hasattr", "delattr"}
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
    ):
        receiver, name = node.args[0], node.args[1].value
    else:
        return None
    if isinstance(name, str) and name.startswith("_") and not name.startswith("__"):
        return receiver, name
    return None


class PrivateAccesses(ast.NodeVisitor):
    """Resolve imported owners. Leave untyped receivers visible for review, not guessed by spelling."""

    def __init__(self, aliases: dict[str, str], classes: Mapping[str, set[str]]) -> None:
        self.bindings = aliases.copy()
        self.classes = classes
        self.constructors = {
            f"{alias}.{name}": path for alias, path in aliases.items() for name in classes[path]
        }
        self.accesses: list[tuple[int, str, str, str | None]] = []

    def owner(self, expression: ast.expr) -> str | None:
        if isinstance(expression, ast.Call):
            name = ast.unparse(expression.func)
            if (target := self.constructors.get(name)) and self.bindings.get(
                name.rsplit(".", 1)[0]
            ) == target:
                return target
        if isinstance(expression, ast.Name):
            return self.bindings.get(expression.id)
        if isinstance(expression, ast.Attribute):
            name = ast.unparse(expression)
            return self.bindings.get(name) or self.constructors.get(name)
        return None

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        outer = self.bindings
        self.bindings = outer.copy()
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                if target := self.owner(item.annotation):
                    self.bindings[f"self.{item.target.id}"] = target
        self.generic_visit(node)
        self.bindings = outer

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for item in node.names:
            alias = item.asname or item.name
            target = self.bindings.get(alias)
            if target and item.name in self.classes[target]:
                self.constructors[alias] = target

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer = self.bindings
        self.bindings = outer.copy()
        args = node.args
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            self.bindings.pop(arg.arg, None)
            if arg.annotation is not None and (target := self.owner(arg.annotation)):
                self.bindings[arg.arg] = target
        self.generic_visit(node)
        if node.name == "__init__":
            outer.update(
                (key, value) for key, value in self.bindings.items() if key.startswith("self.")
            )
        self.bindings = outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def bind(self, expression: ast.expr, target: str | None) -> None:
        if isinstance(expression, ast.Name):
            name = expression.id
        elif (
            isinstance(expression, ast.Attribute)
            and isinstance(expression.value, ast.Name)
            and expression.value.id == "self"
        ):
            name = f"self.{expression.attr}"
        else:
            return
        self.bindings.pop(name, None)
        if target:
            self.bindings[name] = target

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        target = self.owner(node.value)
        for name in node.targets:
            self.bind(name, target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.generic_visit(node)
        target = self.owner(node.annotation)
        if not target and node.value is not None:
            target = self.owner(node.value)
        self.bind(node.target, target)

    def generic_visit(self, node: ast.AST) -> None:
        if access := private_access(node):
            receiver, name = access
            label = ast.unparse(receiver)
            if label not in ("self", "cls"):
                self.accesses.append((node.lineno, label, name, self.owner(receiver)))
        super().generic_visit(node)


def layers(texts: Mapping[str, str], *, instances: list[str] | None = None) -> set[str]:
    """Return stable rule/source/target identities without line-number churn."""

    trees = {
        path: ast.parse(text, filename=path) for path, text in texts.items() if path.endswith(".py")
    }
    modules = {module_of(path): path for path in trees}
    classes = {
        path: {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        for path, tree in trees.items()
    }
    graph: dict[str, set[str]] = defaultdict(set)
    result = set()
    for path, tree in trees.items():
        if not path.startswith(("core/", "desktop/", "workspace/")):
            continue
        aliases = imports(path, tree, modules)
        for target in set(aliases.values()) - {path}:
            graph[path].add(target)
            result.update(f"{rule}|{path}|{target}" for rule in layer_rules(path, target))
        scan = PrivateAccesses(aliases, classes)
        scan.visit(tree)
        for line, receiver, name, target in scan.accesses:
            if target and PurePosixPath(path).parent != PurePosixPath(target).parent:
                result.add(f"L6|{path}|{target}:{name}")
            elif target is None and instances is not None:
                instances.append(f"{path}:{line} {receiver}.{name}")
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            for alias in node.names:
                target = aliases.get(alias.asname or alias.name)
                if (
                    target
                    and alias.name.startswith("_")
                    and not alias.name.startswith("__")
                    and target != path
                    and PurePosixPath(path).parent != PurePosixPath(target).parent
                ):
                    result.add(f"L6|{path}|{target}:{alias.name}")
    for group in components(graph):
        result.add("L5|" + "|".join(group))
    for a, b in (("core/fusion/", "core/session/"), ("core/fusion/", "core/provider/")):
        forward = any(
            p.startswith(a) and any(t.startswith(b) for t in ts) for p, ts in graph.items()
        )
        backward = any(
            p.startswith(b) and any(t.startswith(a) for t in ts) for p, ts in graph.items()
        )
        if forward and backward:
            result.add(f"L5.package|{a}|{b}")
    return result


def residue(texts: Mapping[str, str], paths: Iterable[str]) -> set[str]:
    """Find old manifest paths and references across production, tests and engineering scripts."""

    existing = set(paths)
    result = set()
    old_names = set()
    for change in CHANGES:
        source, destination = change["src"], change["dst"]
        if not source or source == destination:
            continue
        if source in existing:
            result.add(f"path|{source}")
        if source.endswith((".py", ".ts")):
            if (
                source.endswith(".py")
                and source not in existing
                and source[:-3] + "/__init__.py" in existing
            ):
                continue
            old_names.add(module_of(source) if source.endswith(".py") else source)
    pattern = re.compile(
        r"(?<![\w/])(?:"
        + "|".join(re.escape(name) for name in sorted(old_names, key=len, reverse=True))
        + r")(?!\w)"
    )
    for path, text in texts.items():
        # The manifest and historical design documents describe the migration itself.
        if path in (
            "dev-tool/architecture/target.py",
            "dev-tool/architecture/baseline.json",
            "dev-tool/architecture/checks.py",
        ):
            continue
        result.update(f"reference|{path}|{match.group()}" for match in pattern.finditer(text))
        result.update(
            f"error|{path}|{name}" for name in OLD_ERRORS if re.search(r"\b" + name + r"\b", text)
        )
    return result


def naming(texts: Mapping[str, str]) -> set[str]:
    """Check the prescribed backend file and public class names without importing credentials."""

    result = set()
    for backend, files in BACKEND_FILES.items():
        for file, suffix in files.items():
            path = f"core/provider/{backend}/{file}.py"
            expected = PREFIXES[backend] + suffix
            if path not in texts:
                result.add(f"file|{path}")
            else:
                names = {n.name for n in ast.parse(texts[path]).body if isinstance(n, ast.ClassDef)}
                if expected not in names:
                    result.add(f"class|{path}|{expected}")
        for file in (
            ("locate", "policy") if backend in ("devin", "factory", "antigravity") else ("errors",)
        ):
            path = f"core/provider/{backend}/{file}.py"
            if path not in texts:
                result.add(f"file|{path}")
    return result


def snapshot(
    root: Path, paths: list[str] | None = None, *, instances: list[str] | None = None
) -> dict[str, list[str]]:
    """Collect a deterministic snapshot of current migration debt."""

    paths = source_files(root) if paths is None else paths
    texts = {
        path: (root / path).read_text(encoding="utf-8-sig")
        for path in paths
        if path.endswith((".py", ".ts", ".tsx", ".js", ".mjs", ".json"))
        and "node_modules" not in PurePosixPath(path).parts
        and path != "dev-tool/architecture/baseline.json"
    }
    return {
        "layers": sorted(layers(texts, instances=instances)),
        "residue": sorted(residue(texts, paths)),
        "naming": sorted(naming(texts)),
    }


def compare(current: Mapping[str, list[str]], baseline: Mapping[str, list[str]]) -> list[str]:
    """Permit existing debt only; an added violation must be repaired in the same change."""

    problems = []
    old_cycles = [
        set(item.split("|")[1:]) for item in baseline.get("layers", ()) if item.startswith("L5|")
    ]
    for kind, items in current.items():
        for item in sorted(set(items) - set(baseline.get(kind, ()))):
            if (
                kind == "layers"
                and item.startswith("L5|")
                and any(set(item.split("|")[1:]) < previous for previous in old_cycles)
            ):
                continue
            problems.append(f"{kind}: {item}")
    return problems


def main() -> int:
    """Check either the working tree or only the shipped source in an installation."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--package", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument(
        "--instances", action="store_true", help="List unresolved private receivers for L6 review"
    )
    args = parser.parse_args()
    paths = None
    if args.package:
        paths = sorted(
            p.relative_to(args.root).as_posix()
            for name in ("core", "desktop", "workspace")
            for p in (args.root / name).rglob("*")
            if p.is_file() and p.suffix in (".py", ".ts")
        )
    instances = [] if args.instances else None
    current = snapshot(args.root, paths, instances=instances)
    for access in instances or ():
        print(access)
    baseline = (
        {} if args.strict else json.loads((HERE / "baseline.json").read_text(encoding="utf-8"))
    )
    problems = compare(current, baseline)
    for problem in problems:
        print(problem)
    print(
        json.dumps(
            {"debt": {k: len(v) for k, v in current.items()}, "new_violations": len(problems)}
        )
    )
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
