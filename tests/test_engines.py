"""The Temporal engine must not lean on the one it replaces (ADR 0016).

`service.py` is frozen and meant to be removed one day. What both engines need
lives in modules of its own, so nothing under `temporal/` may import it.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import ci_triage

TEMPORAL = Path(ci_triage.__file__).parent / "temporal"
FROZEN = "ci_triage.service"


def _imports(source: str) -> set[str]:
    """Every module a file in `temporal/` names in an import, wherever it is
    written: most of the activities' imports are inside the functions."""
    out: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            # `from ..service import x`, counted from ci_triage.temporal.
            package = ["ci_triage", "temporal"][: 3 - node.level] if node.level else []
            module = ".".join([*package, *([node.module] if node.module else [])])
            out |= {module} | {f"{module}.{alias.name}" for alias in node.names}
    return out


@pytest.mark.parametrize("source", [
    "import ci_triage.service", "from ci_triage import service",
    "from ci_triage.service import decide", "from ..service import decide", "from .. import service",
    "def f():\n    from ci_triage.service import decide",
])
def test_every_way_of_importing_the_frozen_engine_is_seen(source):
    assert FROZEN in _imports(source)


def test_nothing_under_temporal_imports_the_frozen_engine():
    files = sorted(TEMPORAL.rglob("*.py"))
    assert files
    assert [f.name for f in files if FROZEN in _imports(f.read_text())] == []


def test_the_temporal_engine_loads_without_the_frozen_one():
    """Nor through a module it shares with it, which the check above cannot see."""
    pytest.importorskip("temporalio")
    modules = ", ".join(f"ci_triage.temporal.{f.stem}" for f in sorted(TEMPORAL.glob("*.py"))
                        if f.stem != "__init__")
    code = f"import sys, {modules}; sys.exit({FROZEN!r} in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr or f"{FROZEN} was imported"
