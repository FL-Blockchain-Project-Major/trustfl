# TrustFL Security Model

## Mandatory proof verification

In production, every coordinator update must include a Groth16 proof and exactly
five public signals. The coordinator checks the signal schema and binds the
client, federation, round, model version, and public commitment before invoking
the configured verifier. Missing, malformed, mismatched, invalid, unavailable,
or unexpectedly failing verification is rejected before artifact storage,
persistence, aggregation, or blockchain submission.

`COORDINATOR_REQUIRE_ZKP=true` and `ZKP_VERIFY_COMMAND` are mandatory in
production. The verifier command must use the reviewed circuit and verification
key mounted through `ZKP_ARTIFACTS_DIR`; a missing or invalid key fails closed.
Proofs and private witnesses are never written to logs.

## Supply-chain and release integrity

CI installs committed Python and npm lockfiles, audits resolved dependencies,
scans workflows and repository contents for secrets, and checks declared
licenses. Third-party Actions are pinned to immutable commit SHAs. Release
images are built with SBOM and provenance attestations, signed with Cosign
keyless signing through GitHub OIDC, and verified before publishing completes.
See [release-integrity](docs/production/release-integrity.md) for verification
and incident procedures.

## Client identity lifecycle

Production enrollment is coordinator- and administrator-controlled. API
registration creates a `PENDING` client record, and only the dedicated admin
credential may approve, suspend, revoke, or rotate a client key. The coordinator
requires an allow-listed Ed25519 proof of possession and rejects identities
whose lifecycle is not `ACTIVE`. Public keys are immutable until an explicit
rotation, which requires re-enrollment.

Private keys remain on clients (currently local Ed25519 key files; KMS/Vault
signing is not yet wired into the client runtime); the API stores only public keys
and lifecycle metadata. Legacy single-secret authentication and automatic
enrollment are rejected in production.

## API authorization, tenant isolation, and abuse protection

Non-public API routes require role-scoped bearer credentials. Read, write, and
administrator permissions are enforced at the route boundary, while federation
scope is derived from the authenticated credential rather than trusted from a
request body. Federation lists, client registration, round creation, artifact
creation, proof submission, and update submission re-check that scope in the
service layer. Cross-federation access returns a non-disclosing `404`.

Production requires Redis for distributed fixed-window rate limiting. Limits are
applied independently per client IP and credential identity, with tighter
limits for update and proof endpoints and `Retry-After` on rejection. Request
bodies are capped at 1 MiB generally and 256 KiB for proof routes. Development
may use the local limiter only when `ENVIRONMENT=development`; production
startup fails when `REDIS_URL` is absent or unavailable.

The API does not expose private credentials or proof material in errors or
logs. Direct resource endpoints that cannot safely derive federation ownership
are administrator-only; this is deliberately conservative until a dedicated
resource authorization policy is introduced.

## Durable round and blockchain consistency

Round records use guarded `CREATED`/`COLLECTING`/`VALIDATING`/`AGGREGATING`/
`COMMITTING`/`COMPLETED` transitions. Accepted updates are persisted before
external blockchain calls and are immutable for a given round/client pair.
Blockchain work is represented by the database-backed `blockchain_outbox` with
stable idempotency keys, bounded exponential retry, and explicit submission
metadata. RPC failure therefore leaves durable recovery work instead of
silently losing the event.

## Circuit scope and limitations

`packages/zkp/circuits/update_commitment.circom` proves knowledge of a private
scalar whose Poseidon hash matches the public commitment and binds that
commitment to client, federation, round, and model-version fields. It does not
prove honest training, gradient validity, model accuracy, or that model weights
equal the private scalar. Artifact integrity remains a separate SHA-256 and
signature control.

## Audit Remediation Status (2026-12-14)
- **Implemented**: Dashboard session middleware (`apps/dashboard/middleware.ts`), registration proof-of-possession before state mutation, round shape quarantine, coordinator `fencing_token` checks, `ENVIRONMENT` defaulting to `production`, `allow_nan=False` canonical JSON, HSTS/CSP/Permissions-Policy headers, and ZKP verification-key SHA-256 pinning.
- **Remaining / Human-Gated**: External smart contract audit, multi-party Groth16 trusted-setup ceremony, KMS/HSM provider selection, and multi-host WAN / live Postgres 2-instance acceptance runs (`NOT EXECUTED / NOT ACCEPTED` until run in target infra).

## Known limitations

- **Not yet wired in runtime**: Vault/KMS key signer (`S11`), full OIDC authorization-code + JWKS verification (`O9`), held-out evaluation gate (`S10`), binary transport (`O6`), and `SafeLocalArtifactStore` (`O7`).
- **Human-gated**: Smart contract audit & multisig (`O2`), Groth16 trusted-setup ceremony (`O4`), and Sepolia redeployment.
