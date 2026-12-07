#!/usr/bin/env python3
"""Render the production Kustomize overlay with validated operator values."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
K8S_ROOT = ROOT / "deploy" / "k8s"
OVERLAY = K8S_ROOT / "overlays" / "production"
DIGEST_PATTERN = re.compile(r"sha256:[a-f0-9]{64}\Z")
HOST_PATTERN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*\Z")
REQUIRED_VALUES = (
    "API_HOST",
    "DASHBOARD_HOST",
    "COORDINATOR_HOST",
    "BLOCKCHAIN_RPC_URL",
    "CORS_ALLOWED_ORIGINS",
    "IPFS_URL",
    "API_IMAGE_DIGEST",
    "COORDINATOR_IMAGE_DIGEST",
    "CLIENT_IMAGE_DIGEST",
    "DASHBOARD_IMAGE_DIGEST",
)


def validate_values(values: dict[str, str]) -> None:
    missing = [name for name in REQUIRED_VALUES if not values.get(name, "").strip()]
    if missing:
        raise ValueError(f"Required production values are missing: {', '.join(missing)}")

    for name in (
        "API_IMAGE_DIGEST",
        "COORDINATOR_IMAGE_DIGEST",
        "CLIENT_IMAGE_DIGEST",
        "DASHBOARD_IMAGE_DIGEST",
    ):
        if not DIGEST_PATTERN.fullmatch(values[name]):
            raise ValueError(f"{name} must be sha256 followed by 64 lowercase hexadecimal digits")

    for name in ("API_HOST", "DASHBOARD_HOST", "COORDINATOR_HOST"):
        if values[name] != values[name].lower() or not HOST_PATTERN.fullmatch(values[name]):
            raise ValueError(f"{name} must be a DNS hostname without a scheme or path")

    for name in ("BLOCKCHAIN_RPC_URL", "CORS_ALLOWED_ORIGINS", "IPFS_URL"):
        parsed = urlparse(values[name])
        allowed_schemes = {"https"} if name != "IPFS_URL" else {"https", "http"}
        if parsed.scheme not in allowed_schemes or not parsed.hostname:
            raise ValueError(f"{name} must be an absolute URL using an allowed scheme")
        if parsed.username or parsed.password or parsed.fragment:
            raise ValueError(f"{name} must not contain credentials or a fragment")
    cors = urlparse(values["CORS_ALLOWED_ORIGINS"])
    if cors.path not in ("", "/") or cors.query:
        raise ValueError("CORS_ALLOWED_ORIGINS must contain only an origin")


def _render_overlay(values: dict[str, str], temp_root: Path) -> Path:
    copied_k8s = temp_root / "k8s"
    shutil.copytree(K8S_ROOT, copied_k8s)
    overlay_path = copied_k8s / "overlays" / "production" / "kustomization.yaml"
    source = overlay_path.read_text(encoding="utf-8")
    source = re.sub(
        r"\$\{([A-Z0-9_]+)\}",
        lambda match: values[match.group(1)],
        source,
    )
    overlay_path.write_text(source, encoding="utf-8")
    return overlay_path.parent


def _kustomize_command() -> list[str]:
    kustomize = shutil.which("kustomize")
    if kustomize:
        return [kustomize, "build"]
    kubectl = shutil.which("kubectl")
    if kubectl:
        return [kubectl, "kustomize"]
    raise RuntimeError("Install kustomize or kubectl to render Kubernetes manifests")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    values = {name: os.getenv(name, "") for name in REQUIRED_VALUES}
    try:
        validate_values(values)
        with tempfile.TemporaryDirectory(prefix="trustfl-k8s-") as temp_dir:
            overlay = _render_overlay(values, Path(temp_dir))
            result = subprocess.run(
                [*_kustomize_command(), str(overlay)],
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                print("Kustomize failed to render the production overlay.", file=sys.stderr)
                if result.stderr:
                    print(result.stderr, file=sys.stderr, end="")
                return result.returncode
            print(result.stdout, end="")
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Production Kubernetes render failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
