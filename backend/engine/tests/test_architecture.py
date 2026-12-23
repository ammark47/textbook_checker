"""The engine must stay independent of the web application."""

import ast
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1]
FORBIDDEN = ("django", "rest_framework", "drf_spectacular", "apps", "config")


def imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


@pytest.mark.parametrize(
    "path", sorted(ENGINE.rglob("*.py")), ids=lambda p: str(p.relative_to(ENGINE))
)
def test_engine_does_not_import_web_framework(path: Path) -> None:
    offending = {module for module in imported_modules(path) if module.split(".")[0] in FORBIDDEN}

    assert not offending, f"{path} imports {sorted(offending)}"
