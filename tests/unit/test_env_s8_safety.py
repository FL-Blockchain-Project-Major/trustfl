import pytest

from packages.env_safety import get_environment, validate_production_safety


def test_environment_defaults_to_production(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    assert get_environment() == "production"


def test_unknown_environment_is_rejected(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "prodution")
    with pytest.raises(RuntimeError, match="Unknown ENVIRONMENT"):
        get_environment()


@pytest.mark.parametrize(
    "env_vars",
    [
        {"COORDINATOR_REQUIRE_SIGNATURES": "false"},
        {"COORDINATOR_INSECURE_DEV_AUTH": "true"},
        {"API_AUTH_REQUIRED": "false"},
        {"TRUSTFL_ARTIFACT_DIR": "/tmp/trustfl-artifacts"},
        {"API_ADMIN_KEY": "trustfl-admin-dev"},
        {"API_READ_KEY": "short"},
        {"API_READ_KEY": "same-secret-key-1234", "API_ADMIN_KEY": "same-secret-key-1234"},
    ],
)
def test_production_refuses_unsafe_switches(monkeypatch, env_vars):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(RuntimeError):
        validate_production_safety()


def test_client_agent_unset_environment_refuses_plain_http(monkeypatch):
    from apps.client.network.agent import DistributedClientAgent

    monkeypatch.delenv("ENVIRONMENT", raising=False)
    with pytest.raises(
        ValueError, match="Plain HTTP to 'http://coordinator:8100' is refused in production"
    ):
        DistributedClientAgent(
            client_id="client_001",
            coordinator_url="http://coordinator:8100",
            train_fn=lambda *_args: ([], 1, {}),
        )
