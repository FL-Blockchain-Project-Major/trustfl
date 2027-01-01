from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

from apps.api.api.middleware.security import _client_ip, _resolve_client_ip
from scripts.split_dataset import split_dataset

REPO = Path(__file__).resolve().parents[2]


def test_split_dataset_carries_over_visdrone_annotations_without_labels(tmp_path: Path):
    src = tmp_path / "src"
    (src / "images").mkdir(parents=True)
    (src / "annotations").mkdir(parents=True)
    for i in range(6):
        (src / "images" / f"img_{i:02d}.jpg").write_bytes(f"jpeg-{i}".encode())
        (src / "annotations" / f"img_{i:02d}.txt").write_text(
            f"10,10,20,20,1,4,0,0 # {i}\n", encoding="utf-8"
        )

    out = tmp_path / "splits"
    manifest = split_dataset(src, out, num_clients=3, seed=42)
    assert manifest["num_clients"] == 3

    seen_images: set[str] = set()
    for idx in (1, 2, 3):
        cid = f"client-{idx:03d}"
        imgs = sorted(p.name for p in (out / cid / "images").iterdir())
        anns = sorted(p.name for p in (out / cid / "annotations").iterdir())
        assert len(imgs) == 2
        assert len(anns) == 2
        assert not (out / cid / "labels").exists()
        assert manifest["clients"][cid]["count"] == 2
        assert manifest["clients"][cid]["paired_annotations"] == 2
        for img_name in imgs:
            assert img_name not in seen_images
            seen_images.add(img_name)
            stem = Path(img_name).stem
            assert (out / cid / "annotations" / f"{stem}.txt").is_file()
    assert len(seen_images) == 6


def test_manual_smoke_test_defaults_and_bind_address():
    text = (REPO / "scripts" / "manual_smoke_test.sh").read_text(encoding="utf-8")
    assert 'IPFS_GATEWAY="${IPFS_GATEWAY:-http://127.0.0.1:8081/ipfs}"' in text
    assert 'NUM_ROUNDS="${FL_NUM_ROUNDS:-3}"' in text
    assert "COORDINATOR_BIND_ADDRESS" in text


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(stat.S_IRWXU)


def test_backup_postgres_rejects_newer_pg_dump_unless_overridden(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(
        bin_dir / "pg_dump",
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == "--version" ]]; then echo "pg_dump (PostgreSQL) 17.2"; exit 0; fi\n'
        'echo "FAKE_DUMP"\n',
    )
    _write_exec(
        bin_dir / "psql",
        "#!/usr/bin/env bash\n"
        'echo "15.10"\n',
    )
    backup_dir = tmp_path / "backups"
    key_file = tmp_path / "backup.key"
    key_file.write_text(base64.b64encode(b"\x02" * 32).decode("ascii") + "\n", encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["BACKUP_DIR"] = str(backup_dir)
    env["BACKUP_ENCRYPTION_KEY_FILE"] = str(key_file)
    env["BACKUP_ENCRYPTION_KEY_ID"] = "k1"
    env["DATABASE_URL"] = "postgresql://trustfl:pw@127.0.0.1:5432/trustfl"

    res = subprocess.run(
        ["bash", str(REPO / "scripts" / "backup_postgres.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode != 0
    assert "pg_dump major version (17) is newer than PostgreSQL server (15)" in res.stderr
    assert "transaction_timeout" in res.stderr

    env["ALLOW_NEWER_PG_DUMP"] = "true"
    res_override = subprocess.run(
        ["bash", str(REPO / "scripts" / "backup_postgres.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res_override.returncode == 0, res_override.stderr
    assert "Created encrypted backup:" in res_override.stdout
    dumps = list(backup_dir.glob("trustfl-*.dump.enc"))
    assert len(dumps) == 1
    assert json.dumps(str(dumps[0]))


def test_trusted_proxy_ip_and_cidr_handling(monkeypatch):
    # Default: no trusted proxies -> ignores X-Forwarded-For
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    assert _resolve_client_ip("172.28.0.10", "203.0.113.5") == "172.28.0.10"

    # Exact IP trusted -> honours valid X-Forwarded-For
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "172.28.0.10")
    req = SimpleNamespace(
        client=SimpleNamespace(host="172.28.0.10"),
        headers={"X-Forwarded-For": "203.0.113.5, 172.28.0.10"},
    )
    assert _client_ip(req) == "203.0.113.5"

    # CIDR range trusted -> honours valid X-Forwarded-For
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "172.28.0.0/24")
    assert _resolve_client_ip("172.28.0.42", "198.51.100.7") == "198.51.100.7"

    # Untrusted peer cannot spoof X-Forwarded-For
    assert _resolve_client_ip("10.0.0.99", "198.51.100.7") == "10.0.0.99"

    # Malformed X-Forwarded-For header is ignored
    assert _resolve_client_ip("172.28.0.10", "not-an-ip-address") == "172.28.0.10"
    assert _resolve_client_ip("172.28.0.10", "999.999.999.999") == "172.28.0.10"
