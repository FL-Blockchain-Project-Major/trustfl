# TrustFL Zero-Knowledge Proof Statement

## What the Circuit Proves
The current Groth16 circuit proves knowledge of a private commitment scalar bound to:
- `clientId`
- `federationId`
- `roundId`
- `modelVersion`

It does **not** currently prove gradient correctness, dataset provenance, or bounded L2 norm inside the arithmetic circuit (bounded-norm range checks are enforced by the coordinator in `apps/coordinator/aggregation.py`).

## Verification Key Pinning
The coordinator pins the SHA-256 of `verification_key.json` via `verify_vkey_sha256()` in `apps/coordinator/zkp_verifier.py` and refuses to verify proofs if the on-disk key does not match.

## Trusted Setup Ceremony
> [!IMPORTANT]
> **BLOCKED-ON-HUMAN**: A multi-party Groth16 trusted-setup ceremony (Phase 1 & Phase 2 Powers of Tau with independent contributors, random beacon, and published transcript) is required before production deployment.
