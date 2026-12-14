# Client Revocation Runbook

## Symptoms
- Compromised or misbehaving client must be removed from the federation.

## Diagnosis
1. Confirm `client_id` and offending `update_id` in audit logs.

## Fix
1. Revoke the client via the API (`POST /clients/{id}/revoke`) and on-chain `ClientRegistry.setClientStatus(id, false)`.

## Rollback
- Re-register or re-activate the client only after key rotation.
