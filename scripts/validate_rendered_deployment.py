#!/usr/bin/env python3
"""Validate rendered TrustFL Kubernetes resources without applying them."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

IMAGE_REGISTRY = "ghcr.io/fl-blockchain-project-major/trustfl"
WORKLOADS = {"trustfl-api", "trustfl-coordinator", "trustfl-dashboard"}
SERVICES = WORKLOADS
REQUIRED_SECRETS = {
    "trustfl-api": "trustfl-api-keys",
    "trustfl-coordinator": "trustfl-coordinator-keys",
    "trustfl-dashboard": "trustfl-dashboard-keys",
}


def _documents(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        return [doc for doc in yaml.safe_load_all(stream) if isinstance(doc, dict)]


def validate_documents(documents: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    deployments = {
        obj.get("metadata", {}).get("name"): obj
        for obj in documents
        if obj.get("kind") == "Deployment"
    }
    services = {
        obj.get("metadata", {}).get("name") for obj in documents if obj.get("kind") == "Service"
    }
    ingresses = [obj for obj in documents if obj.get("kind") == "Ingress"]
    missing_workloads = WORKLOADS - deployments.keys()
    if missing_workloads:
        errors.append(f"Missing Deployments: {', '.join(sorted(missing_workloads))}")
    missing_services = SERVICES - services
    if missing_services:
        errors.append(f"Missing Services: {', '.join(sorted(missing_services))}")
    if not ingresses:
        errors.append("Missing Ingress resources")

    ingress_hosts: set[str] = set()
    ingress_backends: set[str] = set()
    for ingress in ingresses:
        spec = ingress.get("spec", {})
        tls_hosts = {host for tls in spec.get("tls", []) for host in tls.get("hosts", [])}
        for rule in spec.get("rules", []):
            host = rule.get("host")
            if not host or host not in tls_hosts:
                errors.append(f"Ingress host {host!r} has no matching TLS host")
            else:
                ingress_hosts.add(host)
            for path in rule.get("http", {}).get("paths", []):
                backend = path.get("backend", {}).get("service", {}).get("name")
                if backend:
                    ingress_backends.add(backend)
    if not ingress_backends or not ingress_backends.issubset(services):
        errors.append("Ingress backends must reference rendered Services")
    if len(ingress_hosts) < 3:
        errors.append("Ingress must expose TLS hosts for API, coordinator, and dashboard")

    for name in sorted(WORKLOADS & deployments.keys()):
        pod_spec = deployments[name].get("spec", {}).get("template", {}).get("spec", {})
        containers = pod_spec.get("containers", [])
        if not containers:
            errors.append(f"{name} has no containers")
            continue
        pod_security = pod_spec.get("securityContext", {})
        if pod_security.get("runAsNonRoot") is not True:
            errors.append(f"{name} pod securityContext must set runAsNonRoot")
        for container in containers:
            image = str(container.get("image", ""))
            if not image.startswith(f"{IMAGE_REGISTRY}/") or not re.search(
                r"@sha256:[a-f0-9]{64}$", image
            ):
                errors.append(f"{name} image is not pinned to a canonical immutable digest")
            env = container.get("env", [])
            secret_names = {
                item.get("valueFrom", {}).get("secretKeyRef", {}).get("name") for item in env
            }
            if REQUIRED_SECRETS[name] not in secret_names:
                errors.append(f"{name} does not reference {REQUIRED_SECRETS[name]}")
            security = container.get("securityContext", {})
            if security.get("readOnlyRootFilesystem") is not True:
                errors.append(f"{name} container must use a read-only root filesystem")
            dropped = security.get("capabilities", {}).get("drop", [])
            if "ALL" not in dropped:
                errors.append(f"{name} container must drop all Linux capabilities")
            if not container.get("readinessProbe") or not container.get("livenessProbe"):
                errors.append(f"{name} must define readiness and liveness probes")

        if name == "trustfl-coordinator":
            claims = {
                volume.get("persistentVolumeClaim", {}).get("claimName")
                for volume in pod_spec.get("volumes", [])
            }
            mounts = {
                mount.get("name"): mount
                for container in containers
                for mount in container.get("volumeMounts", [])
            }
            if "trustfl-zkp-artifacts" not in claims:
                errors.append("Coordinator must mount the trustfl-zkp-artifacts PVC")
            zkp_mount = mounts.get("zkp-artifacts", {})
            if zkp_mount.get("readOnly") is not True:
                errors.append("Coordinator ZKP artifact mount must be read-only")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        errors = validate_documents(_documents(args.manifest))
    except (OSError, yaml.YAMLError) as exc:
        print(f"Unable to validate rendered manifests: {exc}", file=sys.stderr)
        return 1
    if errors:
        print("Rendered deployment validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"Rendered deployment invariants passed: {args.manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
