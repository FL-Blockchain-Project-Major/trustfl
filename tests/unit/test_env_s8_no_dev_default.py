import ast
import pathlib


def test_no_environment_development_default_in_apps_or_packages():
    offenders = []
    for root in ("apps", "packages"):
        for p in pathlib.Path(root).rglob("*.py"):
            if 'getenv("ENVIRONMENT", "development")' in p.read_text(encoding="utf-8"):
                offenders.append(str(p))
    assert offenders == [], f"Found ENVIRONMENT=development defaults: {offenders}"


def test_environment_is_read_only_by_the_shared_helper():
    """Keep every runtime ENVIRONMENT read behind packages.env_safety."""
    helper = pathlib.Path("packages/env_safety.py")
    offenders = []
    for root in ("apps", "packages", "scripts"):
        for path in pathlib.Path(root).rglob("*.py"):
            if "node_modules" in path.parts:
                continue
            if path == helper:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "getenv"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "ENVIRONMENT"
                ):
                    continue
                offenders.append(f"{path}:{node.lineno}")
    assert offenders == [], f"Direct ENVIRONMENT reads must use packages.env_safety: {offenders}"
