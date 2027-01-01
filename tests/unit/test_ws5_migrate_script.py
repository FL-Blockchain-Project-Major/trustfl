from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml
from sqlalchemy import create_engine, inspect, text

REPO = Path(__file__).resolve().parents[2]
MIGRATE_SCRIPT = REPO / "scripts" / "migrate.sh"


def _run_migrate(db_url: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["ENVIRONMENT"] = "staging"
    return subprocess.run(
        ["bash", str(MIGRATE_SCRIPT)],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_migrate_refuses_app_tables_without_alembic_version(tmp_path: Path):
    db_path = tmp_path / "untracked.db"
    db_url = f"sqlite:///{db_path}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE federations (id VARCHAR(64) PRIMARY KEY)"))
    engine.dispose()

    res = _run_migrate(db_url)
    assert res.returncode != 0
    assert "alembic_version" in res.stderr
    assert "docker compose down -v" in res.stderr
    assert "alembic -c apps/api/alembic.ini stamp head" in res.stderr

    engine = create_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    assert "alembic_version" not in tables


def test_compose_orders_db_migrate_api_coordinator():
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert "migrate" in services
    assert services["migrate"]["depends_on"]["db"]["condition"] == "service_healthy"
    assert (
        services["api"]["depends_on"]["migrate"]["condition"]
        == "service_completed_successfully"
    )
    assert (
        services["coordinator"]["depends_on"]["migrate"]["condition"]
        == "service_completed_successfully"
    )
