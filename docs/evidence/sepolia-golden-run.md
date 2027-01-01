# Sepolia Golden Run Evidence

Public, non-secret record of the end-to-end Sepolia testnet run.

## Configuration Summary

- **Mode:** `ENVIRONMENT=staging` on `api` and `coordinator` (`development` on the 3 local clients)
- **Signer:** HashiCorp Vault Transit Ed25519 key (`trustfl-coordinator`); signing key prefix `Zv8XpMmQPWGEBsva` across all 3 rounds
- **ZKP:** Pinned verification key (`ZKP_VKEY_SHA256`)
- **Clients:** 3 local clients, 3 rounds
- **Verification:** `scripts/verify_round.py` returned `OK` for rounds 1, 2, and 3 against the Sepolia `TrainingRoundRegistry`

## Deployed Contracts & Accounts (Sepolia)

| Role / Contract | Address |
|---|---|
| `TrainingRoundRegistry` | [`0x386D038C7658dA682bD50F9c10222364a147d85D`](https://sepolia.etherscan.io/address/0x386D038C7658dA682bD50F9c10222364a147d85D) |
| `ClientRegistry` | [`0x4506b27E3EE546C6F8FD324c5b390B2D20B3bC56`](https://sepolia.etherscan.io/address/0x4506b27E3EE546C6F8FD324c5b390B2D20B3bC56) |
| `UpdateRegistry` | [`0xb53014dAEba48B04Dc3133338833A90aC6A351E3`](https://sepolia.etherscan.io/address/0xb53014dAEba48B04Dc3133338833A90aC6A351E3) |
| Coordinator wallet | [`0x519AB332c4AF410811bfF69CCB1617880146e935`](https://sepolia.etherscan.io/address/0x519AB332c4AF410811bfF69CCB1617880146e935) |
| Deployer wallet | [`0x41842a282Ab7502bd293028fe8f8337d0f2eCB44`](https://sepolia.etherscan.io/address/0x41842a282Ab7502bd293028fe8f8337d0f2eCB44) |

## Round Timing & Transactions

Because Sepolia transactions are serialized and wait for confirmation, round durations were **3:23**, **5:00**, and **4:48** minutes (requiring `FL_ROUND_TIMEOUT_SECONDS=300`; round 2 ran right up to the 300s timeout).

| Round | Duration | `createRound` | `activateRound` | `finalizeRound` |
|---|---|---|---|---|
| 1 | 3:23 | [`f4a596ba...a61d`](https://sepolia.etherscan.io/tx/0xf4a596ba5db2dd62838474b507828559eaddf7e85be217bd1b64b1febf63a61d) | [`d2e40f47...7d1f`](https://sepolia.etherscan.io/tx/0xd2e40f47431b88f5d5f97d8c2e62a34d341dd02dc6881ffdd62d1bcd9b777d1f) | [`1d611e4c...460b`](https://sepolia.etherscan.io/tx/0x1d611e4c15239ce726bb6281eb77f5fdedc8dd37ce27f09c54acf8ebc133460b) |
| 2 | 5:00 | [`87e4e617...320e`](https://sepolia.etherscan.io/tx/0x87e4e6171432229d05cc10937ed59650ee316b5145b7fb6149b0c9de65a1320e) | [`e5d89c34...13ba`](https://sepolia.etherscan.io/tx/0xe5d89c3425bf0cdca1446ebc2dd2da3cf7ad977c55197256be525d3acbea13ba) | [`9d2f2e83...a1ec`](https://sepolia.etherscan.io/tx/0x9d2f2e836a88d38f5bd658c5092bbb258472d94201c2721235739ecb50e9a1ec) |
| 3 | 4:48 | [`c8f2f1d3...2b44`](https://sepolia.etherscan.io/tx/0xc8f2f1d38136cb98a7dd8f7730ad056d141eab48c6e8dcf684d01acaca422b44) | [`26dda22b...b587`](https://sepolia.etherscan.io/tx/0x26dda22b89213d6266aae2fd2d450cfbe46f702cf77cacf1020075900753b587) | [`7d87c29e...4667`](https://sepolia.etherscan.io/tx/0x7d87c29e785edd3f27a9382fa9b0afba5ce05e64e5c4e5201b08b38f984a4667) |

## Verification Command

```bash
for r in 1 2 3; do
  python3 scripts/verify_round.py \
    --api-url http://127.0.0.1:8000 \
    --round-id "${r}" \
    --ipfs-gateway http://127.0.0.1:8081/ipfs \
    --rpc-url "${SEPOLIA_RPC_URL}" \
    --round-registry-address 0x386D038C7658dA682bD50F9c10222364a147d85D \
    --require-coordinator-signature
done
```
