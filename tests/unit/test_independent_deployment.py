from __future__ import annotations

import base64
from pathlib import Path

import pytest

from apps.client.main import (
    _load_client_identity,
    _validate_production_client_configuration,
)
from apps.client.network.agent import validate_coordinator_endpoint
from packages.crypto.trustfl_crypto.keys import ClientIdentity
from packages.crypto.trustfl_crypto.provision import (
    MAX_PROVISIONED_CLIENTS,
    provision_client_identities,
)
from scripts.render_k8s import REQUIRED_VALUES, _render_overlay, validate_values


def test_provisioning_keeps_private_keys_out_of_public_allowlist_directory(tmp_path):
    public_dir = tmp_path / "public"
    private_dirs = {
        f"client_{index:03d}": tmp_path / f"private-{index:03d}" for index in range(1, 4)
    }

    allowlist = provision_client_identities(
        public_dir,
        num_clients=3,
        min_clients=2,
        client_key_dirs=private_dirs,
    )

    assert set(allowlist) == set(private_dirs)
    assert {path.name for path in public_dir.iterdir()} == {"allowlist.json"}
    for client_id, key_dir in private_dirs.items():
        key_path = key_dir / "private.pem"
        assert key_path.is_file()
        assert key_path.stat().st_mode & 0o077 == 0
        assert key_path.read_bytes()
        assert allowlist[client_id]

    assert (
        provision_client_identities(
            public_dir,
            num_clients=3,
            min_clients=2,
            client_key_dirs=private_dirs,
        )
        == allowlist
    )


def test_provisioning_rejects_reused_private_key_directory(tmp_path):
    shared_dir = tmp_path / "shared"
    with pytest.raises(ValueError, match="distinct private key directory"):
        provision_client_identities(
            tmp_path / "public",
            num_clients=2,
            client_key_dirs={"client_001": shared_dir, "client_002": shared_dir},
        )


def test_provisioning_rejects_private_directories_inside_public_allowlist_directory(tmp_path):
    public_dir = tmp_path / "public"
    private_dirs = {
        f"client_{index:03d}": public_dir / "private" / f"client_{index:03d}"
        for index in range(1, 3)
    }

    with pytest.raises(ValueError, match="separate from the public allowlist directory"):
        provision_client_identities(
            public_dir,
            num_clients=2,
            client_key_dirs=private_dirs,
        )


def test_provisioning_requires_isolated_directory_for_every_client(tmp_path):
    with pytest.raises(ValueError, match="every configured client"):
        provision_client_identities(
            tmp_path / "public",
            num_clients=2,
            client_key_dirs={"client_001": tmp_path / "client_001"},
        )


def test_provision_cli_expands_private_root_for_configured_client_count(tmp_path, monkeypatch):
    import sys

    from packages.crypto.trustfl_crypto import provision

    public_dir = tmp_path / "public"
    private_root = tmp_path / "private"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "provision",
            "--keys-dir",
            str(public_dir),
            "--num-clients",
            "3",
            "--client-key-root",
            str(private_root),
        ],
    )

    provision.main()

    assert {path.name for path in public_dir.iterdir()} == {"allowlist.json"}
    assert {path.name for path in private_root.iterdir()} == {
        "client_001",
        "client_002",
        "client_003",
    }


@pytest.mark.parametrize("num_clients", [1, MAX_PROVISIONED_CLIENTS])
def test_local_provisioning_persists_exactly_configured_client_identities(tmp_path, num_clients):
    public_dir = tmp_path / "public"
    private_root = tmp_path / "private"
    key_dirs = {
        f"client_{index:03d}": private_root / f"client_{index:03d}"
        for index in range(1, num_clients + 1)
    }

    allowlist = provision_client_identities(
        public_dir,
        num_clients=num_clients,
        client_key_dirs=key_dirs,
    )

    assert set(allowlist) == set(key_dirs)
    assert len(allowlist) == num_clients
    for key_dir in key_dirs.values():
        key_path = key_dir / "private.pem"
        assert key_path.is_file()
        assert key_path.stat().st_mode & 0o077 == 0


def test_local_provisioning_fails_closed_above_four_clients(tmp_path):
    with pytest.raises(ValueError, match="at most 4 clients"):
        provision_client_identities(tmp_path / "public", num_clients=5)


def test_compose_client_profiles_reject_unprovisioned_slots():
    from apps.client.main import _validate_compose_client_slot

    _validate_compose_client_slot("client_001", 1)
    _validate_compose_client_slot("client_004", MAX_PROVISIONED_CLIENTS)
    with pytest.raises(ValueError, match="not provisioned"):
        _validate_compose_client_slot("client_004", 3)
    with pytest.raises(ValueError, match="between 1 and 4"):
        _validate_compose_client_slot("client_001", 5)


def test_production_client_identity_loading_never_generates_a_key(tmp_path, monkeypatch):
    key_path = tmp_path / "missing.pem"
    monkeypatch.setenv("FL_KEY_STORE", "file")

    with pytest.raises(FileNotFoundError, match="identity key is missing"):
        _load_client_identity(
            "client_001",
            keys_dir=str(tmp_path / "keys"),
            identity_path=str(key_path),
            environment="production",
        )

    assert not key_path.exists()
    assert not (tmp_path / "keys").exists()


def test_production_client_loads_only_owner_private_identity(tmp_path, monkeypatch):
    identity_path = tmp_path / "client.pem"
    expected = ClientIdentity.generate("client_001")
    identity_path.write_bytes(expected.private_key_pem)
    identity_path.chmod(0o600)
    monkeypatch.setenv("FL_KEY_STORE", "file")

    actual = _load_client_identity(
        "client_001",
        keys_dir=str(tmp_path / "unused"),
        identity_path=str(identity_path),
        environment="production",
    )

    assert actual.public_key_b64 == expected.public_key_b64
    assert not (tmp_path / "unused").exists()


def test_production_clients_reject_automatic_ids_and_missing_key_store(tmp_path, monkeypatch):
    monkeypatch.delenv("FL_KEY_STORE", raising=False)
    with pytest.raises(RuntimeError, match="explicit FL_CLIENT_ID"):
        _load_client_identity(
            "auto",
            keys_dir=str(tmp_path / "keys"),
            identity_path="",
            environment="production",
        )
    with pytest.raises(RuntimeError, match="FL_KEY_STORE=file or environment"):
        _load_client_identity(
            "client_001",
            keys_dir=str(tmp_path / "keys"),
            identity_path="",
            environment="production",
        )


def test_production_client_requires_coordinator_tls_and_zkp_artifacts(tmp_path, monkeypatch):
    artifacts = tmp_path / "zkp"
    artifacts.mkdir()
    monkeypatch.setenv("ZKP_ARTIFACTS_DIR", str(artifacts))
    with pytest.raises(FileNotFoundError, match="ZKP artifacts are missing"):
        _validate_production_client_configuration("https://coordinator.example.test", None)

    for artifact in ("update_commitment.wasm", "update_commitment.zkey", "verification_key.json"):
        (artifacts / artifact).write_text("runtime artifact", encoding="utf-8")
    _validate_production_client_configuration("https://coordinator.example.test", None)

    with pytest.raises(ValueError, match="Plain HTTP"):
        validate_coordinator_endpoint(
            "http://coordinator.example.test",
            environment="production",
            ca_bundle=None,
        )


def test_file_identity_key_store_rejects_shared_permissions(tmp_path, monkeypatch):
    key_path = tmp_path / "client.pem"
    key_path.write_bytes(ClientIdentity.generate("client_001").private_key_pem)
    key_path.chmod(0o644)
    monkeypatch.setenv("FL_KEY_STORE", "file")

    with pytest.raises(PermissionError, match="group/world accessible"):
        _load_client_identity(
            "client_001",
            keys_dir=str(tmp_path / "keys"),
            identity_path=str(key_path),
            environment="production",
        )


def test_kustomize_renderer_requires_immutable_digests_and_substitutes_in_temp_copy(tmp_path):
    values = {
        "API_HOST": "api.example.test",
        "DASHBOARD_HOST": "dashboard.example.test",
        "COORDINATOR_HOST": "coordinator.example.test",
        "BLOCKCHAIN_RPC_URL": "https://rpc.example.test",
        "CORS_ALLOWED_ORIGINS": "https://dashboard.example.test",
        "IPFS_URL": "https://ipfs.example.test",
        "API_IMAGE_DIGEST": f"sha256:{'a' * 64}",
        "COORDINATOR_IMAGE_DIGEST": f"sha256:{'b' * 64}",
        "CLIENT_IMAGE_DIGEST": f"sha256:{'c' * 64}",
        "DASHBOARD_IMAGE_DIGEST": f"sha256:{'d' * 64}",
    }
    assert set(values) == set(REQUIRED_VALUES)
    validate_values(values)

    rendered = _render_overlay(values, tmp_path)
    rendered_source = (rendered / "kustomization.yaml").read_text(encoding="utf-8")
    assert "${" not in rendered_source
    assert "coordinator.example.test" in rendered_source
    assert values["API_IMAGE_DIGEST"] in rendered_source
    assert (
        Path(__file__).parents[2] / "deploy/k8s/overlays/production/kustomization.yaml"
    ).read_text(encoding="utf-8").find("${API_HOST}") >= 0

    values["API_IMAGE_DIGEST"] = "latest"
    with pytest.raises(ValueError, match="API_IMAGE_DIGEST"):
        validate_values(values)

    values["API_IMAGE_DIGEST"] = f"sha256:{'a' * 64}"
    values["API_HOST"] = "API.example.test"
    with pytest.raises(ValueError, match="API_HOST"):
        validate_values(values)


def test_environment_identity_keystore_accepts_b64_secret(monkeypatch):
    identity = ClientIdentity.generate("client_001")
    monkeypatch.setenv(
        "FL_PRIVATE_KEY_PEM_B64",
        base64.b64encode(identity.private_key_pem).decode("ascii"),
    )
    monkeypatch.setenv("FL_KEY_STORE", "environment")

    actual = _load_client_identity(
        "client_001",
        keys_dir="/unused",
        identity_path="",
        environment="production",
    )

    assert actual.public_key_b64 == identity.public_key_b64


def test_kubernetes_coordinator_mounts_large_zkp_artifacts_from_read_only_pvc():
    root = Path(__file__).parents[2]
    deployment = (root / "deploy/k8s/base/coordinator-deployment.yaml").read_text(encoding="utf-8")
    helm_values = (root / "deploy/helm/trustfl/values.yaml").read_text(encoding="utf-8")
    helm_template = (root / "deploy/helm/trustfl/templates/deployment-coordinator.yaml").read_text(
        encoding="utf-8"
    )

    assert "claimName: trustfl-zkp-artifacts" in deployment
    assert "name: zkp-artifacts\n          configMap:" not in deployment
    assert 'zkpArtifactsClaim: "trustfl-zkp-artifacts"' in helm_values
    assert "coordinator.zkpArtifactsClaim" in helm_template


def test_kubernetes_images_use_the_release_registry_namespace():
    root = Path(__file__).parents[2]
    manifest_paths = (
        root / "deploy/k8s/base/api-deployment.yaml",
        root / "deploy/k8s/base/coordinator-deployment.yaml",
        root / "deploy/k8s/base/dashboard-deployment.yaml",
        root / "deploy/k8s/overlays/production/kustomization.yaml",
    )
    for path in manifest_paths:
        content = path.read_text(encoding="utf-8")
        assert "ghcr.io/fl-blockchain-project-major/trustfl/" in content
        assert "ghcr.io/sayam-1705/trustfl/" not in content

    chart_values = (root / "deploy/helm/trustfl/values.yaml").read_text(encoding="utf-8")
    assert 'imageRegistry: "ghcr.io/fl-blockchain-project-major/trustfl"' in chart_values


def test_published_workflow_and_deployment_references_share_canonical_ghcr_namespace():
    root = Path(__file__).parents[2]
    canonical = "ghcr.io/fl-blockchain-project-major/trustfl"
    workflow = (root / ".github/workflows/publish.yml").read_text(encoding="utf-8")
    assert f"images: {canonical}/" in workflow
    assert f"subject-name: {canonical}/" in workflow
    assert f"IMAGE: {canonical}/" in workflow

    deployment_files = (
        ".github/workflows/ci.yml",
        "docker-compose.published.yml",
        "deploy/k8s/base/api-deployment.yaml",
        "deploy/k8s/base/coordinator-deployment.yaml",
        "deploy/k8s/base/dashboard-deployment.yaml",
        "deploy/k8s/overlays/production/kustomization.yaml",
        "deploy/helm/trustfl/values.yaml",
        "scripts/validate_deployment.py",
        "scripts/verify_release.sh",
        "DEPLOYMENT.md",
        "docs/MANUAL_DEPLOYMENT_SETUP.md",
        "docs/production/production-deployment.md",
        "docs/production/release-integrity.md",
    )
    for relative_path in deployment_files:
        content = (root / relative_path).read_text(encoding="utf-8")
        assert canonical in content, relative_path
        if relative_path != "scripts/validate_deployment.py":
            assert "ghcr.io/sayam-1705/trustfl" not in content, relative_path
