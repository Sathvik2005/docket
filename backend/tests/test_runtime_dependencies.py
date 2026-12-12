"""Every third-party module the app imports is a runtime dependency (M16 fresh-install finding).

A clean `uv sync --no-dev` image once failed to start because `httpx`, used by the
delivery worker and the demo proxy, was only a dev dependency. This scans the
package's imports and checks each distribution against `[project].dependencies`.
"""

import ast
import re
import sys
import tomllib
from importlib.metadata import PackageNotFoundError, packages_distributions, requires
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "intakeflow"


def _name(requirement: str) -> str:
    return re.split(r"[\[<>=!~ ;]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def _closure(names: set[str]) -> set[str]:
    """The runtime dependencies plus everything they require (their non-extra requirements)."""
    seen: set[str] = set()
    todo = list(names)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            reqs = requires(name) or []
        except PackageNotFoundError:
            continue
        todo += [_name(r) for r in reqs if "extra ==" not in r]
    return seen


def test_imported_distributions_are_runtime_dependencies() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    runtime = _closure({_name(r) for r in project["dependencies"]})
    dists = packages_distributions()
    missing: dict[str, set[str]] = {}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for mod in modules:
                top = mod.split(".")[0]
                if top == "intakeflow" or top in sys.stdlib_module_names:
                    continue
                names = {d.lower().replace("_", "-") for d in dists.get(top, [top])}
                if not names & runtime:
                    missing.setdefault(top, set()).add(str(path.relative_to(SRC)))
    assert not missing, f"imported but not runtime dependencies: {missing}"
