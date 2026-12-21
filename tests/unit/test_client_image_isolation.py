"""The client image ships apps/client and packages/ only, never apps/coordinator.

Regression: the WP3b client agent imported apps.coordinator.network.request_auth, which
crashed every client container at startup with ModuleNotFoundError while the unit tests
(which have the whole repo on the path) stayed green.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_BLOCKER = """
import sys

class _NoCoordinator:
    def find_spec(self, name, path=None, target=None):
        if name == "apps.coordinator" or name.startswith("apps.coordinator."):
            raise ModuleNotFoundError(f"No module named {name!r} (not in the client image)")
        return None

sys.meta_path.insert(0, _NoCoordinator())
import apps.client.network.agent  # noqa: F401
print("client agent imported without apps.coordinator")
"""


def test_client_agent_imports_without_coordinator_package() -> None:
    packages = REPO_ROOT / "packages"
    pythonpath = os.pathsep.join(
        [str(p) for p in sorted(packages.iterdir()) if p.is_dir()] + [str(REPO_ROOT)]
    )
    env = {**os.environ, "PYTHONPATH": pythonpath, "ENVIRONMENT": "development"}
    result = subprocess.run(
        [sys.executable, "-c", _BLOCKER],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert "imported without apps.coordinator" in result.stdout
