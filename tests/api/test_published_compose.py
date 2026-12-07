from pathlib import Path

PUBLISHED_COMPOSE = Path(__file__).parents[2] / "docker-compose.published.yml"


def test_published_compose_is_fail_closed_for_production():
    compose = PUBLISHED_COMPOSE.read_text()

    assert "ENVIRONMENT=production" in compose
    assert "${TRUSTFL_VERSION:?TRUSTFL_VERSION must be set to a pinned release}" in compose
    assert "${API_READ_KEY:?API_READ_KEY must be set}" in compose
    assert "${API_WRITE_KEY:?API_WRITE_KEY must be set}" in compose
    assert "${API_ADMIN_KEY:?API_ADMIN_KEY must be set}" in compose
    assert "${COORDINATOR_PRIVATE_KEY:?COORDINATOR_PRIVATE_KEY must be set}" in compose
    assert "${COORDINATOR_ENROLLMENT_TOKEN:?COORDINATOR_ENROLLMENT_TOKEN must be set}" in compose
    assert "${BLOCKCHAIN_RPC_URL:?BLOCKCHAIN_RPC_URL must be set}" in compose
    assert (
        "${BLOCKCHAIN_CONTRACTS_DIR:?BLOCKCHAIN_CONTRACTS_DIR must point to a directory containing contracts.json}"
        in compose
    )
    assert "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD must be set}" in compose
    assert "${CORS_ALLOWED_ORIGINS:?CORS_ALLOWED_ORIGINS must be set}" in compose
    assert "${FL_DATASET_DIR:?FL_DATASET_DIR must point to the client dataset}" in compose


def test_published_compose_does_not_provision_development_blockchain():
    compose = PUBLISHED_COMPOSE.read_text()

    assert "\n  hardhat:\n" not in compose
    assert "\n  contract-deployer:\n" not in compose
    assert "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80" not in compose
    assert "trustfl-read-dev" not in compose
    assert "trustfl-write-dev" not in compose
    assert "trustfl-admin-dev" not in compose


def test_published_compose_provisions_zkp_artifacts_for_api_and_coordinator():
    import yaml

    data = yaml.safe_load(PUBLISHED_COMPOSE.read_text())
    services = data["services"]
    api_svc = services["api"]
    coord_svc = services["coordinator"]

    api_env = "\n".join(api_svc["environment"])
    coord_env = "\n".join(coord_svc["environment"])
    assert "ZKP_ARTIFACTS_DIR=/zkp-artifacts" in api_env
    assert "ZKP_ARTIFACTS_DIR=/zkp-artifacts" in coord_env
    assert "ZKP_VERIFY_COMMAND=node /app/packages/zkp/src/verify-cli.js" in api_env
    assert "ZKP_VERIFY_COMMAND=node /app/packages/zkp/src/verify-cli.js" in coord_env

    expected_mount = "${ZKP_ARTIFACTS_DIR:?ZKP_ARTIFACTS_DIR must contain the pinned ZKP artifacts}:/zkp-artifacts:ro"
    assert expected_mount in api_svc.get("volumes", [])
    assert expected_mount in coord_svc.get("volumes", [])
    assert "/health/ready" in " ".join(api_svc["healthcheck"]["test"])


def test_compose_service_urls_and_host_ports_are_overridable():
    development = (PUBLISHED_COMPOSE.parent / "docker-compose.yml").read_text()
    published = PUBLISHED_COMPOSE.read_text()

    for compose in (development, published):
        assert "${DATABASE_URL:-" in compose
        assert "${IPFS_URL:-" in compose
        assert "${IPFS_API_URL:-" in compose
        assert "${REDIS_URL:-" in compose
        assert "${FL_COORDINATOR_URL:-http://coordinator:8100}" in compose
        assert "${INTERNAL_API_URL:-http://api:8000}" in compose
        assert "${API_BIND_ADDRESS:-127.0.0.1}" in compose
        assert "${COORDINATOR_BIND_ADDRESS:-127.0.0.1}" in compose
        assert "${DASHBOARD_BIND_ADDRESS:-127.0.0.1}" in compose
        assert "${PROMETHEUS_BIND_ADDRESS:-127.0.0.1}" in compose


def test_api_zkp_readiness_fails_closed_when_artifacts_missing(monkeypatch, tmp_path):
    import json
    import sys

    from apps.api.api.routers import health

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", f"{sys.executable} {tmp_path / 'verify.py'}")
    monkeypatch.delenv("ZKP_ARTIFACTS_DIR", raising=False)
    assert health._zkp_ready() is False

    # Missing verification_key.json must fail closed
    empty_dir = tmp_path / "empty_zkp"
    empty_dir.mkdir()
    monkeypatch.setenv("ZKP_ARTIFACTS_DIR", str(empty_dir))
    assert health._zkp_ready() is False

    # Missing ZKP_VERIFY_COMMAND must fail closed even when key exists
    (empty_dir / "verification_key.json").write_text(
        json.dumps({"protocol": "groth16", "curve": "bn128", "nPublic": 5}),
        encoding="utf-8",
    )
    monkeypatch.delenv("ZKP_VERIFY_COMMAND", raising=False)
    assert health._zkp_ready() is False

    # The verifier executable, entry point and key schema must all be present.
    verifier = tmp_path / "verify.py"
    verifier.write_text("pass\n", encoding="utf-8")
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", f"{sys.executable} {verifier}")
    assert health._zkp_ready() is True
    (empty_dir / "verification_key.json").write_text("{}", encoding="utf-8")
    assert health._zkp_ready() is False


def test_ipfs_storage_readiness_checks_the_ipfs_api_response(monkeypatch):
    import json

    from apps.api.api.routers import health

    class Response:
        def __init__(self, body: dict[str, str]):
            self.body = json.dumps(body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return self.body

    monkeypatch.setenv("STORAGE_BACKEND", "ipfs")
    monkeypatch.setenv("IPFS_API_URL", "http://ipfs:5001/")
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response({"ID": "local-node"})

    monkeypatch.setattr(health.urllib.request, "urlopen", fake_urlopen)
    assert health._storage_ready() is True
    assert requests[0][0].full_url == "http://ipfs:5001/api/v0/id"
    assert requests[0][0].method == "POST"
    assert requests[0][1] == 3

    monkeypatch.setattr(health.urllib.request, "urlopen", lambda *_args, **_kwargs: Response({}))
    assert health._storage_ready() is False


def test_readiness_returns_service_unavailable_and_safe_check_states(monkeypatch):
    from fastapi.testclient import TestClient

    from apps.api.api.routers import health
    from apps.api.main import app

    monkeypatch.setattr(health, "_database_ready", lambda: False)
    monkeypatch.setattr(health, "_redis_ready", lambda: True)
    monkeypatch.setattr(health, "_zkp_ready", lambda: True)
    monkeypatch.setattr(health, "_storage_ready", lambda: False)

    response = TestClient(app).get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "checks": {
            "database": "unavailable",
            "redis": "ready",
            "zkp": "ready",
            "storage": "unavailable",
        },
    }
