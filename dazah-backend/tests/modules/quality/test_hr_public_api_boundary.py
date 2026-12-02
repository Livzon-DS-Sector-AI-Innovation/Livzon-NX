import ast
from pathlib import Path


def test_quality_imports_hr_only_through_its_public_api() -> None:
    quality_root = Path(__file__).resolve().parents[3] / "app/modules/quality"
    hr_module = "app.modules.hr"
    violations: list[str] = []
    for path in quality_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module == hr_module:
                imports = [f"{hr_module}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports = [node.module]
            else:
                continue
            for name in imports:
                if (name == hr_module or name.startswith(f"{hr_module}.")) and (
                    name != f"{hr_module}.public_api"
                ):
                    violations.append(f"{path.name}:{node.lineno} {name}")
    assert not violations, "\n".join(violations)
