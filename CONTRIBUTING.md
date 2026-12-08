# Contributing to TrustFL

## Development setup

TrustFL uses Python 3.11+, Node.js 22, and npm. Docker is needed for the
container and Compose checks; the Python suite also includes tests that start
local IPFS and blockchain test processes.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
pip install --no-deps -e .
npm --prefix packages/zkp ci
npm --prefix packages/contracts ci
npm --prefix apps/dashboard ci
```

Copy `.env.example` to `.env` only for local application runs. Never commit
`.env`, real credentials, client private keys, datasets, model checkpoints, or
generated proving keys.

## Before opening a pull request

Run the checks relevant to the change, and include the actual output summary in
the pull request:

```bash
ruff check .
pytest tests/ -v --tb=short
npm --prefix packages/zkp test
npm --prefix packages/contracts test
npm --prefix apps/dashboard test -- --runInBand
python scripts/validate_deployment.py
python scripts/validate_supply_chain.py
git diff --check
```

The main CI pipeline additionally runs PostgreSQL migration and row-lock
acceptance, Python integrations, Kubernetes/Helm rendering and schema
validation, container builds, supply-chain scans, and the Compose lifecycle.
Do not replace an integration dependency with a mock to make acceptance pass.
The genuine VisDrone test is opt-in and requires the private dataset and model
weights; report it as not executed when those prerequisites are unavailable.

## Change expectations

- Preserve fail-closed authentication, identity binding, TLS, signatures,
  replay protection, ZKP verification, blockchain checks, and artifact
  integrity.
- Add focused tests for new behavior and update directly related documentation.
- Do not publish production images or claim production readiness from a local
  build or manifest render alone.
- Do not commit generated datasets, private material, test credentials, or
  machine-specific outputs.
- Use a pull request for changes to `main`; required CI checks and review rules
  are defined by repository settings.
