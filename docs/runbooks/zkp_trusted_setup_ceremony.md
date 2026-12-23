# ZKP Multi-Party Trusted-Setup Ceremony Runbook (BLOCKED-ON-HUMAN)

> **Status**: `BLOCKED-ON-HUMAN` — contributors are informed but not yet scheduled. Until this ceremony is completed, the ZKP setup is **development-grade**.

## Prerequisites
- `snarkjs` installed (`npm install -g snarkjs` or `npx snarkjs`).
- `N >= 3` independent contributors on separate machines.

## Phase 1: Powers of Tau
1. Initialize:
   ```bash
   snarkjs powersoftau new bn128 14 pot14_0000.ptau -v
   ```
2. Each contributor `i = 1..N` adds entropy:
   ```bash
   snarkjs powersoftau contribute pot14_000{i-1}.ptau pot14_000{i}.ptau --name="Contributor $i" -v
   ```
3. Apply a public random beacon (e.g. Drand / Bitcoin block hash) and prepare Phase 2:
   ```bash
   snarkjs powersoftau beacon pot14_000N.ptau pot14_beacon.ptau <BEACON_HEX> 10 -n="Final Beacon"
   snarkjs powersoftau prepare phase2 pot14_beacon.ptau pot14_final.ptau -v
   snarkjs powersoftau verify pot14_final.ptau
   ```

## Phase 2: Circuit-Specific Setup
1. Compile circuit & initialize `.zkey`:
   ```bash
   snarkjs groth16 setup circuit.r1cs pot14_final.ptau circuit_0000.zkey
   ```
2. Each contributor `i = 1..N` contributes:
   ```bash
   snarkjs zkey contribute circuit_000{i-1}.zkey circuit_000{i}.zkey --name="Contributor $i" -v
   ```
3. Apply public random beacon, verify, and export `verification_key.json`:
   ```bash
   snarkjs zkey beacon circuit_000N.zkey circuit_final.zkey <BEACON_HEX> 10 -n="Final Beacon"
   snarkjs zkey verify circuit.r1cs pot14_final.ptau circuit_final.zkey
   snarkjs zkey export verificationkey circuit_final.zkey verification_key.json
   ```
4. **Publish & Pin**: Publish the full transcript, compute `sha256sum verification_key.json`, and pin `TRUSTFL_ZKP_VKEY_SHA256` in production config and CI.
