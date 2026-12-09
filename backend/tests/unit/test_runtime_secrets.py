"""Every Function must declare the shared Secret Manager secrets.

All Functions run main.py, which imports every module, so a Function without them can
fail on import or at runtime. Checked from source, so no secrets or emulator are needed.
"""

import ast
from pathlib import Path


FUNCTIONS = Path(__file__).resolve().parents[2] / "functions"
SKIP_DIRS = {"venv", ".venv", "site-packages", "scripts", "__pycache__"}


def _function_decorators():
    for path in FUNCTIONS.rglob("*.py"):
        if SKIP_DIRS & set(path.relative_to(FUNCTIONS).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id.endswith("_fn")
                ):
                    yield f"{path.relative_to(FUNCTIONS)}:{node.name}", dec


def _declares_runtime_secrets(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg != "secrets":
            continue
        if isinstance(kw.value, ast.Name) and kw.value.id == "RUNTIME_SECRETS":
            return True
        if isinstance(kw.value, ast.List):
            return any(
                isinstance(e, ast.Starred) and isinstance(e.value, ast.Name) and e.value.id == "RUNTIME_SECRETS"
                for e in kw.value.elts
            )
    return False


def test_every_function_declares_runtime_secrets():
    found = dict(_function_decorators())
    assert "main.py:health" in found, "decorator scan found nothing; update the scan"
    missing = sorted(name for name, call in found.items() if not _declares_runtime_secrets(call))
    assert not missing, f"add secrets=RUNTIME_SECRETS to: {missing}"
