# TrustFL host setup guide

The host runs the coordinator and every supporting service; the clients only train. This guide takes a machine with nothing installed to a running coordinator that three remote clients can join over Tailscale. Every command has a Linux form and a Windows form (Windows runs the same Linux commands inside WSL2).

The matching guide for the client machines is [client_setup.md](client_setup.md).

## Overview

**What runs on the host:** Postgres, IPFS, Redis, the API, the dashboard, the coordinator and a persistent Vault (the coordinator's signing key). The coordinator talks to Sepolia for on-chain records. No dataset is needed on the host.

**How clients connect:** every machine joins one Tailscale network. The coordinator listens only on the host's Tailscale address (port 8100), never on the public internet. Each client is also checked by its own signing key against an allowlist you build in Step 4.

| Item | Linux host | Windows host |
| --- | --- | --- |
| OS | Ubuntu 22.04 or 24.04 (64-bit) | Windows 10 22H2 or 11 with virtualization on in BIOS |
| RAM | 8 GB minimum, 16 GB better | 16 GB (WSL2 and Docker share it) |
| Free disk | 30 GB | 40 GB |
| Where commands run | Normal terminal | Ubuntu terminal inside WSL2 (PowerShell only where marked) |
| Software | Docker Engine, Git, Python 3, Tailscale | Docker Desktop, WSL2 Ubuntu, Git, Tailscale for Windows |
| Accounts | A Tailscale login in your tailnet | Same |

**Have ready before you start:** the secret files from your first machine (Step 2 lists them), the ZKP ceremony `final/` folder, the Google OIDC client details if you want dashboard sign-in, and a funded Sepolia wallet for the coordinator.

> ⚠️ This multi-host path has not yet been run end to end. If a step fails, keep the log output of that one service and fix that step only.

## Step 1: Install the software

Install Docker, Git, Python and Tailscale, then note the host's Tailscale address. Use one of the two paths below.

### Linux (Ubuntu or Debian)

```bash
sudo apt update
sudo apt install -y git curl ca-certificates python3 python3-venv python3-pip jq

# Docker Engine with the compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# Log out and back in (or run: newgrp docker) so the group applies

# Tailscale
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` prints a login link. Open it and sign in with the account that is in your tailnet.

Check everything:

```bash
docker --version && docker compose version
git --version && python3 --version
tailscale ip -4          # prints 100.x.y.z  -> this is HOST_TS_IP, write it down
```

### Windows (WSL2 route)

1. Open **PowerShell as Administrator** and install WSL2 with Ubuntu, then reboot:

```powershell
wsl --install -d Ubuntu
```

2. After the reboot, Ubuntu opens and asks for a username and password. Set them.
3. Install **Docker Desktop** from docker.com. In Settings, turn on *Use the WSL 2 based engine*, then under Resources → WSL Integration enable **Ubuntu**.
4. Install **Tailscale for Windows** from tailscale.com/download and sign in with the tailnet account.
5. Limit WSL memory so Windows stays responsive. Create `C:\Users\<you>\.wslconfig`:

```ini
[wsl2]
memory=8GB
swap=4GB
```

```powershell
wsl --shutdown
```

6. Open the **Ubuntu** app. Everything from here on runs there:

```bash
sudo apt update
sudo apt install -y git curl ca-certificates python3 python3-venv python3-pip jq
docker --version && docker compose version     # works because of WSL integration
```

7. Read the Tailscale address in **PowerShell** (the Windows app owns it, not WSL):

```powershell
tailscale ip -4          # prints 100.x.y.z  -> this is HOST_TS_IP
```

> ℹ️ Keep Docker Desktop running whenever the host is up. On Windows, also keep the PC from sleeping (Settings → System → Power) so the coordinator stays reachable.

## Step 2: Get the code and the secret files

Clone the repository, create a locked-down secrets folder, and bring your secret files over. Commands are identical on Linux and in the Windows Ubuntu terminal.

```bash
git clone https://github.com/FL-Blockchain-Project-Major/trustfl ~/trustfl
cd ~/trustfl
mkdir -p ~/trustfl-secrets && chmod 700 ~/trustfl-secrets
```

Copy these files from your first machine into `~/trustfl-secrets/` on the host:

| File | Holds | Copy it? |
| --- | --- | --- |
| `trustfl.env` | Database password, API keys, signing secrets | Yes |
| `sepolia-rpc.txt` | Sepolia RPC URL (contains your Alchemy key) | Yes |
| `sepolia-deployer.txt` | Throwaway wallet that deploys contracts | Yes |
| `sepolia-coordinator.txt` | Throwaway wallet the coordinator uses | Yes |
| `oidc-client-secret.txt` | Google sign-in secret (dashboard login only) | Only if you want dashboard login |
| `backup.key` | Backup encryption key | Yes |
| `vault-init.json`, Vault volume | Old Vault keys | **No.** The host gets a fresh Vault in Step 3. |

**How to move the files.** Tailscale's Taildrop is encrypted and free.

On the machine that has the files (Linux terminal, or PowerShell on Windows):

```bash
tailscale file cp ~/trustfl-secrets/trustfl.env HOSTNAME:
```

Repeat for each file. `HOSTNAME` is the host's name in the Tailscale admin console. On the host, receive them into the secrets folder:

```bash
sudo tailscale file get ~/trustfl-secrets/
sudo chown -R $USER:$USER ~/trustfl-secrets
chmod 600 ~/trustfl-secrets/*
ls -l ~/trustfl-secrets
```

On a Windows host, run `tailscale file get` in PowerShell to a Windows folder, then copy it into WSL:

```powershell
tailscale file get C:\Users\<you>\Downloads\secrets
```

```bash
cp /mnt/c/Users/<you>/Downloads/secrets/* ~/trustfl-secrets/
chmod 600 ~/trustfl-secrets/*
```

Never paste these files into chat, email or a shared drive. If you prefer fresh secrets instead, run `bash scripts/gen_local_secrets.sh` and follow its output, then fund new throwaway Sepolia wallets from a faucet.

## Step 3: Vault, contracts, ZKP files and the environment script

This step creates the coordinator's signing key, deploys fresh contracts for the new database, and writes the script that sets every variable. Run it in the Linux terminal or the Windows Ubuntu terminal.

### 3a. ZKP ceremony files

Copy the `final/` folder of your ceremony (it holds the wasm, the zkey and `verification_key.json`; these files are public) to `~/trustfl-secrets/zkp-ceremony/`, then check the pinned hash:

```bash
mkdir -p ~/trustfl-secrets/zkp-ceremony
# copy the files in (Taildrop, as in Step 2), then:
sha256sum ~/trustfl-secrets/zkp-ceremony/verification_key.json
# expected: ee92295df5a69228297d26a92be8cdbd4956aa7f25a98e1d2c7d8eb72d4e502d
```

The hash must match. If you re-ran the ceremony, use your new hash everywhere below. Once it matches, save it as the pinned value the coordinator will check against:

```bash
sha256sum ~/trustfl-secrets/zkp-ceremony/verification_key.json | cut -d' ' -f1 > ~/trustfl-secrets/zkp-vkey.sha256
chmod 600 ~/trustfl-secrets/zkp-vkey.sha256
cat ~/trustfl-secrets/zkp-vkey.sha256      # must print the same 64-character value as above
```

### 3b. Environment script

Create `~/trustfl-secrets/stack-env.sh`. Replace `HOST_TS_IP` with the address from Step 1.

```bash
cat > ~/trustfl-secrets/stack-env.sh <<'EOF'
set -a; source "$HOME/trustfl-secrets/trustfl.env"; set +a
cd "$HOME/trustfl"

# Overlays: staging + Sepolia + ZKP + Vault + remote clients (+ oidc for dashboard login)
export COMPOSE_FILE="docker-compose.yml:docker-compose.oidc.yml:docker-compose.zkp.yml:docker-compose.vault.yml:docker-compose.staging.yml:docker-compose.sepolia.yml:docker-compose.remote-control-plane.yml"
export COMPOSE_PROFILES=""            # no clients run on the host

# Network: coordinator reachable only on the Tailscale address
export COORDINATOR_BIND_ADDRESS="HOST_TS_IP"
export TRUSTFL_ALLOWLIST_FILE="$HOME/trustfl-secrets/allowlist.json"
export TRUSTFL_CLIENT_001_KEY_DIR="$HOME/trustfl-secrets/unused-key-dir"   # placeholder, Compose requires it

# Chain
export SEPOLIA_RPC_URL="$(tr -d '[:space:]' < "$HOME/trustfl-secrets/sepolia-rpc.txt")"
export COORDINATOR_PRIVATE_KEY="0x$(grep -oE '[0-9a-fA-F]{64}' "$HOME/trustfl-secrets/sepolia-coordinator.txt")"

# ZKP
export ZKP_CEREMONY_DIR="$HOME/trustfl-secrets/zkp-ceremony"
export ZKP_VKEY_SHA256="$(tr -d '[:space:]' < "$HOME/trustfl-secrets/zkp-vkey.sha256")"

# Vault signing token (created in 3c)
if [ -f "$HOME/trustfl-secrets/coordinator-vault-token" ]; then
  export COORDINATOR_VAULT_TOKEN="$(tr -d '[:space:]' < "$HOME/trustfl-secrets/coordinator-vault-token")"
fi

# Training shape
export FL_MIN_CLIENTS=3 FL_NUM_CLIENTS=3 FL_NUM_ROUNDS=3 FL_ROUND_TIMEOUT_SECONDS=300
EOF
chmod 600 ~/trustfl-secrets/stack-env.sh
mkdir -p ~/trustfl-secrets/unused-key-dir
```

If you do not want Google sign-in on this host yet, remove `docker-compose.oidc.yml:` from the `COMPOSE_FILE` line. The dashboard then still runs locally, just without login.

### 3c. Create the Vault signing key

The first time, Compose needs a placeholder token while Vault is being created. The bootstrap script handles that.

```bash
cd ~/trustfl
source ~/trustfl-secrets/stack-env.sh
bash scripts/vault_bootstrap.sh
bash scripts/vault_backup.sh
source ~/trustfl-secrets/stack-env.sh     # reload so the new token is picked up
ls -l ~/trustfl-secrets/coordinator-vault-token ~/trustfl-secrets/vault-init.json
```

Keep `vault-init.json` (it holds the unseal keys) in a safe offline place. Never run `docker volume prune` or `docker system prune --volumes` while Vault is stopped; that deletes its data.

### 3d. Deploy fresh contracts

The host has a new database, and a contract's round numbers cannot be reused, so deploy new contracts. Load the Sepolia deployer key for this shell only:

```bash
source ~/trustfl-secrets/stack-env.sh
export DEPLOYER_PRIVATE_KEY="0x$(grep -oE '[0-9a-fA-F]{64}' ~/trustfl-secrets/sepolia-deployer.txt)"
bash scripts/deploy_sepolia.sh
```

The script prints three contract addresses and writes `packages/contracts/deployments/sepolia/contracts.json`. Then give the coordinator wallet permission to write to them:

```bash
export COORD_ADDR="$(grep -oE '0x[0-9a-fA-F]{40}' ~/trustfl-secrets/sepolia-coordinator.txt | head -1)"
docker run --rm -v "$PWD/packages/contracts:/app" -w /app \
  -e SEPOLIA_RPC_URL -e DEPLOYER_PRIVATE_KEY -e COORD_ADDR node:22.13-alpine \
  node --input-type=module -e '
import { ethers } from "ethers";
import fs from "fs";
const d = JSON.parse(fs.readFileSync("deployments/sepolia/contracts.json"));
const p = new ethers.JsonRpcProvider(process.env.SEPOLIA_RPC_URL);
const w = new ethers.Wallet(process.env.DEPLOYER_PRIVATE_KEY, p);
const role = ethers.id("COORDINATOR_ROLE");
for (const [name, c] of Object.entries(d.contracts)) {
  const k = new ethers.Contract(c.address, ["function grantRole(bytes32,address)", "function hasRole(bytes32,address) view returns (bool)"], w);
  await (await k.grantRole(role, process.env.COORD_ADDR)).wait();
  console.log(name, "granted:", await k.hasRole(role, process.env.COORD_ADDR));
}'
unset DEPLOYER_PRIVATE_KEY
```

All three lines must print `granted: true`. Check balances: the coordinator wallet needs about 0.05 ETH of Sepolia test ETH for three rounds.

## Step 4: Build the client allowlist and start the services

The coordinator only accepts clients whose public key is on the allowlist. Each client machine generates its own key pair ([client guide](client_setup.md), Step 3) and sends you a single line containing its **public** key. Never ask for a private key.

### 4a. Build the allowlist

Save each received line into its own file. Each line looks like `{"client_001": "<base64 public key>"}`.

```bash
cd ~/trustfl
nano ~/trustfl-secrets/c1.json     # paste client_001's line, save
nano ~/trustfl-secrets/c2.json     # client_002
nano ~/trustfl-secrets/c3.json     # client_003

python3 scripts/build_allowlist.py --out ~/trustfl-secrets/allowlist.json \
  ~/trustfl-secrets/c1.json ~/trustfl-secrets/c2.json ~/trustfl-secrets/c3.json
cat ~/trustfl-secrets/allowlist.json
```

The script rejects duplicate IDs, duplicate keys and malformed keys. The file must list `client_001`, `client_002` and `client_003`.

### 4b. Open the port for Tailscale only

Linux with `ufw`:

```bash
sudo ufw allow in on tailscale0 to any port 8100 proto tcp
sudo ufw status
```

Windows: no change is normally needed, because the coordinator port is bound to the Tailscale address only. If a client cannot connect later, allow inbound TCP 8100 for the Tailscale network profile in Windows Defender Firewall.

### 4c. Start in the right order

Vault starts sealed, so it comes first. Load the environment in every new terminal before running Compose.

```bash
cd ~/trustfl
source ~/trustfl-secrets/stack-env.sh

docker compose up -d vault-server
bash scripts/vault_unseal.sh             # last lines: Initialized true, Sealed false

docker compose up -d db api              # database and API
docker compose run --rm migrate          # creates the tables (safe to repeat)
docker compose up -d                     # coordinator, IPFS, Redis, dashboard

docker compose ps
```

`migrate`, `client-init` and `contract-deployer` showing **Exited** is normal. Everything else should be `Up` or `healthy`.

### 4d. Check the coordinator is reachable

On the host, use the Tailscale address (the coordinator is not bound to localhost):

```bash
curl -s http://HOST_TS_IP:8100/health
docker compose logs --tail 30 coordinator
```

The log should end with `Coordinator running ... min_clients=3 num_rounds=3`. From a client machine, the same `curl` must answer; if it does not, fix Tailscale before going further.

Now tell the clients the host is ready. Training starts automatically once all three have registered.

> ⚠️ The `client-init` service also creates throwaway keys for local test clients. Enrollment should be limited to the allowlist file, but this combination has not been run yet. If a client is rejected at registration even though its key is on the allowlist, send the last 30 lines of the coordinator log to the maintainers.

## Step 5: Verify, operate and troubleshoot

### 5a. Watch a training run

```bash
cd ~/trustfl && source ~/trustfl-secrets/stack-env.sh
docker compose logs -f coordinator | grep -E "registered|Round|Finalizing|Training complete"
```

Expected: three `Client registered` lines, then `Round 1 started with 3 clients`. On Sepolia a round takes about 3 to 5 minutes because each chain write must confirm. After round 3 the log says `Training complete. 3 rounds finished.`

### 5b. Prove the results

Create a small Python environment once, then verify each round against the database, IPFS and the coordinator signature:

```bash
python3 -m venv ~/trustfl-verify
source ~/trustfl-verify/bin/activate
pip install -r requirements-dev.txt

for r in 1 2 3; do
  python3 scripts/verify_round.py --api-url http://127.0.0.1:8000 --round-id $r \
    --ipfs-gateway http://127.0.0.1:8081/ipfs --require-coordinator-signature \
    --rpc-url "$SEPOLIA_RPC_URL" \
    --round-registry-address <TrainingRoundRegistry address from contracts.json>
done
```

Every round must print `OK`. Open the `TrainingRoundRegistry` address on sepolia.etherscan.io to see the transactions.

### 5c. Day-to-day commands

| Task | Command |
| --- | --- |
| Status | `docker compose ps` |
| Logs of one service | `docker compose logs --tail 50 coordinator` |
| Stop, keep all data | `docker compose stop` |
| Start again after a reboot | Repeat Step 4c (Vault must be unsealed again) |
| Restart one container | `docker start trustfl-coordinator-1` |
| Back up the database | `bash scripts/backup_postgres.sh` |
| Back up Vault | `bash scripts/vault_backup.sh` |

**Never** use `docker compose down -v` (deletes the database and Vault volumes) or `docker system prune --volumes`. After any wipe you must redeploy contracts (Step 3d), rebuild the allowlist and re-register the clients.

### 5d. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Coordinator exits with `403 Forbidden` on signing | Vault is sealed | `bash scripts/vault_unseal.sh`, then start the coordinator again |
| Compose says a variable is missing | Environment not loaded in this terminal | `source ~/trustfl-secrets/stack-env.sh` |
| Clients cannot reach `HOST_TS_IP:8100` | Tailscale not connected, wrong bind address or firewall | Check `tailscale status` on both ends and Step 4b |
| A client is rejected at registration | Its public key is not on the allowlist or changed | Rebuild the allowlist (Step 4a) and restart the coordinator |
| Errors about the round being stale or invalid | Contracts reused with a fresh database | Redeploy contracts (Step 3d) |
| Rounds time out | Not all three clients online, or chain confirmation slower than the timeout | Bring the missing client up, or raise `FL_ROUND_TIMEOUT_SECONDS` |
| Out of memory | Host has too little RAM | Close other programs; on Windows raise the WSL memory in `.wslconfig` |

When something else fails, collect the last 30 lines of that service's log (`docker compose logs --tail 30 <service>`). Do not share env files, keys, tokens or the output of `docker compose config`, which prints secrets.
