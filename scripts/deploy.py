#!/usr/bin/env python3
"""Provider-neutral deployment preflight and lifecycle commands for TrustFL."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = {
    "development": ROOT / "docker-compose.yml",
    "published": ROOT / "docker-compose.published.yml",
}


class DeploymentError(RuntimeError):
    """A safe-to-display deployment validation or connectivity error."""


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_endpoint(name: str, url: str, *, allow_http_loopback: bool) -> urllib.parse.ParseResult:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError as exc:
        raise DeploymentError(f"{name}: endpoint URL is malformed") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise DeploymentError(f"{name}: endpoint must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise DeploymentError(f"{name}: user information and URL fragments are not accepted")
    try:
        port = parsed.port
    except ValueError as exc:
        raise DeploymentError(f"{name}: endpoint has an invalid port") from exc
    if port is not None and not 1 <= port <= 65535:
        raise DeploymentError(f"{name}: endpoint port must be between 1 and 65535")
    if parsed.scheme != "https" and not (allow_http_loopback and _is_loopback(parsed.hostname)):
        raise DeploymentError(f"{name}: HTTPS is required for non-loopback endpoints")
    return parsed


def _request_json(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    ssl_context: ssl.SSLContext,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5, context=ssl_context) as response:
            decoded = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code != 503:
            raise DeploymentError(f"service returned HTTP status {exc.code}") from exc
        try:
            with exc:
                decoded = json.loads(exc.read())
        except (json.JSONDecodeError, UnicodeDecodeError) as parse_exc:
            raise DeploymentError("unavailable service returned an invalid response") from parse_exc
        if (
            not isinstance(decoded, dict)
            or decoded.get("status") != "degraded"
            or not isinstance(decoded.get("checks"), dict)
        ):
            raise DeploymentError("service returned HTTP status 503") from exc
    if not isinstance(decoded, dict):
        raise DeploymentError("service returned an unexpected response")
    return decoded


def _check_service(
    name: str,
    url: str,
    *,
    method: str,
    payload: dict[str, Any] | None,
    ssl_context: ssl.SSLContext,
    allow_http_loopback: bool,
) -> None:
    parsed = _validate_endpoint(name, url, allow_http_loopback=allow_http_loopback)
    try:
        socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as exc:
        raise DeploymentError(f"{name}: DNS resolution failed") from exc
    try:
        body = _request_json(
            url,
            method=method,
            data=json.dumps(payload).encode() if payload is not None else None,
            ssl_context=ssl_context,
        )
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        raise DeploymentError(f"{name}: connection, TLS, or JSON response check failed") from exc

    if name == "api" and body.get("status") != "ready":
        checks = body.get("checks", {})
        unavailable = sorted(
            key for key, value in checks.items() if value == "unavailable"
        ) if isinstance(checks, dict) else []
        detail = f" ({', '.join(unavailable)})" if unavailable else ""
        raise DeploymentError(f"{name}: readiness failed{detail}")
    if name == "coordinator" and body.get("status") != "ok":
        raise DeploymentError(f"{name}: health check failed")
    if name == "ipfs" and not body.get("ID"):
        raise DeploymentError(f"{name}: IPFS identity response is invalid")
    if name == "blockchain" and (body.get("error") or not isinstance(body.get("result"), str)):
        raise DeploymentError(f"{name}: JSON-RPC response is invalid")


def _compose_command(profile: str, project_name: str, env_file: Path | None) -> list[str]:
    compose_file = COMPOSE_FILES[profile]
    command = ["docker", "compose", "--project-name", project_name, "-f", str(compose_file)]
    if env_file is not None:
        if not env_file.is_file():
            raise DeploymentError("the requested environment file does not exist")
        command.extend(["--env-file", str(env_file.resolve())])
    return command


def _run_compose(command: list[str], *, quiet: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        action = command[len(command) - 1] if command else "command"
        raise DeploymentError(
            f"docker compose {action} failed (exit {result.returncode}); "
            "inspect local configuration and dependency availability"
        )
    if not quiet and result.stdout:
        print(result.stdout, end="")
    return result


def _compose_health(command: list[str]) -> int:
    result = _run_compose([*command, "ps", "--all", "--format", "json"], quiet=True)
    output = result.stdout.strip()
    if not output:
        services: list[dict[str, Any]] = []
    else:
        try:
            parsed = json.loads(output)
        except json.JSONDecodeError:
            parsed = [json.loads(line) for line in output.splitlines() if line.strip()]
        if isinstance(parsed, dict):
            services = [parsed]
        elif isinstance(parsed, list) and all(isinstance(item, dict) for item in parsed):
            services = parsed
        else:
            raise DeploymentError("docker compose returned an unexpected container status format")
    if not services:
        raise DeploymentError("no Compose containers exist for this project")

    failed = False
    for service in services:
        name = str(service.get("Service") or service.get("Name") or "unknown")
        state = str(service.get("State") or "unknown").lower()
        health = str(service.get("Health") or "").lower()
        exit_code = service.get("ExitCode")
        completed = state == "exited" and str(exit_code) == "0"
        ready = state == "running" and health in {"", "healthy"}
        status = "ready" if ready else ("completed" if completed else "not-ready")
        print(f"{name}: {status}")
        failed = failed or not (ready or completed)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    compose_parser = argparse.ArgumentParser(add_help=False)
    compose_parser.add_argument("--profile", choices=sorted(COMPOSE_FILES), default="development")
    compose_parser.add_argument(
        "--project-name",
        default=os.getenv("COMPOSE_PROJECT_NAME", "trustfl"),
        help="isolates Compose containers and persistent named volumes",
    )
    compose_parser.add_argument(
        "--env-file",
        type=Path,
        help="Compose environment file; omitted means Compose's normal .env lookup",
    )

    for action in ("validate", "up", "down", "status", "health"):
        subparsers.add_parser(action, parents=[compose_parser])

    preflight = subparsers.add_parser("preflight")
    preflight.add_argument("--api-url", required=True, help="API base URL")
    preflight.add_argument("--coordinator-url", required=True, help="Coordinator base URL")
    preflight.add_argument("--ipfs-api-url", help="IPFS API base URL")
    preflight.add_argument("--blockchain-rpc-url", help="EVM JSON-RPC URL")
    preflight.add_argument("--ca-bundle", type=Path, help="additional trusted CA bundle")
    preflight.add_argument(
        "--allow-http-loopback",
        action="store_true",
        help="allow plain HTTP only for loopback endpoints used in local development",
    )

    args = parser.parse_args(argv)
    try:
        if args.action == "preflight":
            ssl_context = ssl.create_default_context(cafile=str(args.ca_bundle) if args.ca_bundle else None)
            checks = [
                ("api", args.api_url.rstrip("/") + "/health/ready", "GET", None),
                ("coordinator", args.coordinator_url.rstrip("/") + "/health", "GET", None),
            ]
            if args.ipfs_api_url:
                checks.append(("ipfs", args.ipfs_api_url.rstrip("/") + "/api/v0/id", "POST", {}))
            if args.blockchain_rpc_url:
                checks.append(
                    (
                        "blockchain",
                        args.blockchain_rpc_url,
                        "POST",
                        {"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
                    )
                )
            failures = []
            for name, url, method, payload in checks:
                try:
                    _check_service(
                        name,
                        url,
                        method=method,
                        payload=payload,
                        ssl_context=ssl_context,
                        allow_http_loopback=args.allow_http_loopback,
                    )
                    print(f"{name}: ready")
                except DeploymentError as exc:
                    failures.append(name)
                    print(str(exc), file=sys.stderr)
            return 1 if failures else 0

        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project_name):
            raise DeploymentError("project name must use lowercase letters, digits, '_' or '-'")
        command = _compose_command(args.profile, args.project_name, args.env_file)
        if args.action == "validate":
            _run_compose([*command, "config", "--quiet"], quiet=True)
            print(f"{args.profile} Compose configuration: valid")
        elif args.action == "up":
            _run_compose([*command, "config", "--quiet"], quiet=True)
            if args.profile == "published":
                _run_compose([*command, "pull"])
                _run_compose([*command, "up", "--detach"])
            else:
                _run_compose([*command, "up", "--detach", "--build"])
            print("Startup requested; run 'health' to verify service status.")
        elif args.action == "down":
            _run_compose([*command, "down", "--remove-orphans"])
            print("Services stopped; persistent volumes were preserved.")
        elif args.action == "status":
            _run_compose([*command, "ps", "--all"])
        elif args.action == "health":
            return _compose_health(command)
        return 0
    except (DeploymentError, OSError, json.JSONDecodeError) as exc:
        print(f"deployment {args.action} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
