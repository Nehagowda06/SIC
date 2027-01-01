"""The import rules of DESIGN.md section 4."""

import ast
import subprocess
import sys

from conftest import ROOT

SRC = ROOT / "src" / "copilot"


def imported(path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.add(node.module)
    return names


def test_contracts_import_nothing_internal():
    for f in (SRC / "contracts").glob("*.py"):
        assert not [n for n in imported(f) if n.startswith("copilot")], f.name


def test_edge_loads_without_llm_gate_api_or_any_web_library():
    """Checked in a fresh interpreter, so indirect imports are caught too."""
    code = "import copilot.edge.__main__, copilot.edge.notice, sys; print('\\n'.join(sys.modules))"
    loaded = set(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split())
    banned = ("copilot.llm", "copilot.gate", "copilot.api", "copilot.evidence",
              "fastapi", "starlette", "uvicorn", "httpx", "requests", "http.client", "urllib.request")
    assert not [m for m in loaded if m.startswith(banned)]


def test_gate_does_no_io():
    allowed = {"__future__", "functools", "itertools", "math", "re", "pydantic", "copilot.contracts", "copilot.contracts.work", "copilot.policy", "copilot.policy.text"}
    for f in (SRC / "gate").glob("*.py"):
        assert imported(f) <= allowed, f.name


def test_scorer_never_loads_the_gate():
    """Checked in a fresh interpreter, so it cannot reach the gate through another module either."""
    code = "import eval.scorer, sys; print('\\n'.join(sys.modules))"
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT).stdout
    assert "eval.scorer" in loaded and "copilot.gate" not in loaded


def test_the_product_never_imports_eval():
    for f in SRC.rglob("*.py"):
        assert not [n for n in imported(f) if n.split(".")[0] in ("eval", "training")], f.name
