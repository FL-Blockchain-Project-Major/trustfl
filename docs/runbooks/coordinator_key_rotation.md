# Coordinator Key Rotation Runbook

1. Provision the new coordinator signing key in your KMS/Vault backend and record its address/public key.
2. Grant the `COORDINATOR_ROLE` to the new address on `ClientRegistry`, `TrainingRoundRegistry`, and `UpdateRegistry` using the admin multisig.
3. Update the coordinator deployment configuration to reference the new `key_id` and roll the coordinator pod/process.
4. Verify the new coordinator successfully submits a round/update transaction on-chain.
5. Revoke `COORDINATOR_ROLE` from the old address on all three contracts.
