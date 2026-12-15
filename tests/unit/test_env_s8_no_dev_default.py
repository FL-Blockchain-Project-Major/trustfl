import pathlib


def test_no_environment_development_default_in_apps_or_packages():
    offenders = []
    for root in ("apps", "packages"):
        for p in pathlib.Path(root).rglob("*.py"):
            if 'getenv("ENVIRONMENT", "development")' in p.read_text(encoding="utf-8"):
                offenders.append(str(p))
    assert offenders == [], f"Found ENVIRONMENT=development defaults: {offenders}"
