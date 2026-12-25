from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path

import pytest


def _require_pg_url() -> str:
    url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not url:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires TRUSTFL_TEST_DATABASE_URL for backup/restore test")
        pytest.skip("TRUSTFL_TEST_DATABASE_URL not configured locally")
    return url


@pytest.mark.timeout(90)
def test_backup_verify_and_restore_rejects_corrupted_backup(tmp_path: Path):
    """Run backup_postgres.sh, verify_backup.sh, and confirm a corrupted byte fails verification."""
    db_url = _require_pg_url()
    pg_url = db_url.replace("postgresql+psycopg://", "postgresql://")

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    key_file = tmp_path / "backup.key"
    key_file.write_text(base64.b64encode(os.urandom(32)).decode("ascii") + "\n", encoding="utf-8")
    os.chmod(key_file, 0o600)

    env = os.environ.copy()
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_ENCRYPTION_KEY_FILE"] = str(key_file)
    env["BACKUP_ENCRYPTION_KEY_ID"] = "ci-test-key"
    env["DATABASE_URL"] = pg_url

    backup_res = subprocess.run(
        ["bash", "scripts/backup_postgres.sh"],
        env=env,
        capture_output=True,
        text=True,
    )
    if backup_res.returncode != 0:
        pytest.fail(
            f"backup_postgres.sh failed ({backup_res.returncode}):\n{backup_res.stdout}\n{backup_res.stderr}"
        )

    archives = sorted(p for p in backup_dir.iterdir() if p.is_file() and p.suffix in {".enc", ".gz", ".bak", ".tar"})
    if not archives:
        archives = sorted(p for p in backup_dir.iterdir() if p.is_file())
    assert archives, f"No backup archive created in {backup_dir}"
    archive = archives[-1]

    verify_ok = subprocess.run(
        ["bash", "scripts/verify_backup.sh", str(archive)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert verify_ok.returncode == 0, f"verify_backup.sh failed:\n{verify_ok.stdout}\n{verify_ok.stderr}"

    # Drop & recreate public schema, then restore using scripts/restore_postgres.sh
    import psycopg

    with psycopg.connect(pg_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS _backup_restore_probe (id INT PRIMARY KEY, val TEXT)")
        conn.execute("INSERT INTO _backup_restore_probe (id, val) VALUES (1, 'ok') ON CONFLICT (id) DO NOTHING")

    # Re-run backup so _backup_restore_probe is inside the archive, then drop it and restore.
    backup_res2 = subprocess.run(
        ["bash", "scripts/backup_postgres.sh"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert backup_res2.returncode == 0, f"second backup failed:\n{backup_res2.stdout}\n{backup_res2.stderr}"
    archives2 = sorted(
        p for p in backup_dir.iterdir() if p.is_file() and p.name.endswith(".dump.enc")
    )
    archive2 = archives2[-1]

    with psycopg.connect(pg_url, autocommit=True) as conn:
        conn.execute("DROP TABLE _backup_restore_probe")

    restore_res = subprocess.run(
        ["bash", "scripts/restore_postgres.sh", str(archive2)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert restore_res.returncode == 0, f"restore_postgres.sh failed:\n{restore_res.stdout}\n{restore_res.stderr}"

    with psycopg.connect(pg_url) as conn:
        row = conn.execute("SELECT val FROM _backup_restore_probe WHERE id = 1").fetchone()
        assert row == ("ok",), f"Restored row mismatch: {row}"

    # Flip one byte in a copy of the archive -> verification must fail.
    corrupt = tmp_path / f"corrupt-{archive.name}"
    raw = bytearray(archive.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    corrupt.write_bytes(bytes(raw))

    verify_bad = subprocess.run(
        ["bash", "scripts/verify_backup.sh", str(corrupt)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert verify_bad.returncode != 0, "Corrupted backup unexpectedly passed verify_backup.sh"
