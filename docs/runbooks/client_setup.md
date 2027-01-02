# TrustFL client setup guide

A client machine trains the shared model on its own images and sends only model updates to the coordinator; the raw images never leave the machine. This guide takes a machine with nothing installed to a running client. Every step has a Windows form (commands run inside WSL2) and a Linux form.

The matching guide for the coordinator machine is [host_setup.md](host_setup.md).

## Overview

**What the client runs:** one container (the YOLO training client). It needs the Tailscale network to reach the host, its own dataset folder, the public ZKP files, and its own private signing key.

**What you get from the host owner before you start:**

| Item | Example | Used for |
| --- | --- | --- |
| Your client ID | `client_002` | Names your key and your updates. Each machine has a different one. |
| Tailscale invite | email invitation | Lets your machine join the private network |
| Coordinator address | `http://100.x.y.z:8100` | Where the client connects |
| ZKP `final/` folder | wasm, zkey, `verification_key.json` | Proof generation; public files |
| Expected key hash | `ee92295df5a6...e502d` | Confirms the ZKP files are the right ones |

**What stays on your machine:** your dataset and your private key (`private.pem`). Send the host one line containing your **public** key, nothing else.

| Item | Windows client | Linux client |
| --- | --- | --- |
| OS | Windows 10 22H2 or 11, virtualization on in BIOS | Ubuntu 22.04 or 24.04 |
| RAM | 8 GB minimum; 16 GB better | 8 GB minimum |
| Free disk | 30 GB (the image is several GB) | 25 GB |
| Software | WSL2 Ubuntu, Docker Desktop, Git, Tailscale | Docker Engine, Git, Tailscale |
| Where commands run | Ubuntu terminal in WSL2 (PowerShell where marked) | Normal terminal |

> ⚠️ The multi-machine run has not yet been done end to end, so expect to report one or two errors. Keep the last 30 lines of the client's log for when that happens.

## Step 1: Install the software

Install the container tools and Tailscale, then confirm the machine can see the host. Use the Windows or the Linux path.

### Windows (WSL2)

1. Open **PowerShell as Administrator**, install WSL2 with Ubuntu, and reboot:

```powershell
wsl --install -d Ubuntu
```

2. After the reboot, the Ubuntu window asks for a username and password. Set them and remember the username (written `<wsl-user>` below).
3. Install **Docker Desktop** from docker.com. In Settings turn on *Use the WSL 2 based engine*, and under Resources → WSL Integration enable **Ubuntu**.
4. Install **Tailscale for Windows** from tailscale.com/download and sign in with the email that received the invite. Accept the invitation to the host's network if prompted.
5. Limit WSL memory so Windows stays responsive. Create `C:\Users\<you>\.wslconfig`:

```ini
[wsl2]
memory=6GB
swap=4GB
```

```powershell
wsl --shutdown
```

6. Open the **Ubuntu** app and install the tools (everything after this runs in Ubuntu):

```bash
sudo apt update
sudo apt install -y git curl ca-certificates
docker --version && docker compose version
```

7. Read your Tailscale address in **PowerShell**, and keep Docker Desktop running whenever the client runs:

```powershell
tailscale ip -4
tailscale status
```

### Linux (Ubuntu or Debian)

```bash
sudo apt update
sudo apt install -y git curl ca-certificates

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# log out and back in so the docker group applies

curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up            # open the printed link and sign in

docker --version && docker compose version
tailscale ip -4
tailscale status
```

### Check you can reach the host (both systems)

Ask the host owner for the coordinator address (`HOST_TS_IP`). In Ubuntu (WSL) or the Linux terminal:

```bash
curl -s http://HOST_TS_IP:8100/health
```

An answer means the network works. No answer means Tailscale is not connected on one side, or the host is not started yet; fix that before continuing. The other steps can still be done in the meantime.

## Step 2: Get the code, the dataset and the ZKP files

The client reads your dataset from a folder you mount into the container. Put the code, the dataset and the ZKP files in the locations below; the commands are the same on Windows (Ubuntu terminal) and Linux.

### 2a. Code and folders

```bash
git clone https://github.com/FL-Blockchain-Project-Major/trustfl ~/trustfl
mkdir -p ~/trustfl-client/keys ~/trustfl-client/zkp ~/data
chmod 700 ~/trustfl-client/keys
```

### 2b. Dataset

The dataset folder must contain exactly these two subfolders:

```
~/data/dataset/
  images/         photos: .jpg, .jpeg or .png
  annotations/    one text file per image, same name: photo1.jpg -> photo1.txt
```

Annotations use the VisDrone text format. No separate `labels/` folder is needed; the client converts the annotations itself and checks every image and annotation pair at start-up. Each client keeps its own data, so no splitting is required.

**Windows.** Copy the dataset from Windows into the Ubuntu file system. It is much faster than reading from `C:`:

```bash
cp -r "/mnt/c/Users/<you>/<path to your dataset folder>" ~/data/dataset
```

**Linux.** Copy or move it:

```bash
cp -r /path/to/your/dataset ~/data/dataset
```

Check the layout and pairing (both systems):

```bash
ls ~/data/dataset
ls ~/data/dataset/images | wc -l
ls ~/data/dataset/annotations | wc -l      # should be about the same number
ls ~/data/dataset/images | head -3
```

If your dataset has other folder names (for example `train/images`), copy the image files into `images/` and the matching `.txt` files into `annotations/`, or tell the host owner the exact layout.

### 2c. ZKP files

The host owner sends you the `final/` folder (wasm, zkey and `verification_key.json`). Put its contents in `~/trustfl-client/zkp/`, then check the hash matches the one the host gave you:

```bash
ls ~/trustfl-client/zkp
sha256sum ~/trustfl-client/zkp/verification_key.json
# expected: ee92295df5a69228297d26a92be8cdbd4956aa7f25a98e1d2c7d8eb72d4e502d
```

If the hash differs, stop and ask the host owner. These files are public, so sending them by any channel is fine.

## Step 3: Build the client image and create your identity key

Your client proves who it is by signing every update with a private key that is created on your machine and never leaves it. The host only needs the matching public key.

### 3a. Build the image

This downloads PyTorch and takes a long time the first time (often 15 to 40 minutes, several GB). Keep the machine awake and connected. Run it in Ubuntu (WSL) on Windows or in a normal terminal on Linux:

```bash
cd ~/trustfl
docker build -f apps/client/Dockerfile -t trustfl-client:local .
docker images | grep trustfl-client
```

### 3b. Create the key

Use **your own** client ID: `client_001`, `client_002` or `client_003`, as assigned by the host owner. Two machines must never use the same ID.

```bash
cd ~/trustfl
bash scripts/generate_client_identity.sh --client-id client_00X --keys-dir ~/trustfl-client/keys
```

The script refuses to overwrite an existing key. It prints **one line** such as:

```
{"client_00X": "AbCd...base64...="}
```

That line is public and is the only thing to send to the host owner, by chat or email. Check the private file exists and stays private:

```bash
ls -l ~/trustfl-client/keys/client_00X/
```

> ⚠️ Never send `private.pem`. Back it up somewhere only you can reach. If you lose it or regenerate it, the host has to rebuild its allowlist and restart the coordinator, because a client cannot swap keys once enrolled.

Wait for the host owner to say the allowlist is built and the coordinator is running before starting the client.

## Step 4: Configure and start the client

A small settings file tells the container where your key, ZKP files and dataset are and where the coordinator lives. Run these in Ubuntu (WSL) on Windows or in a terminal on Linux.

### 4a. Settings file

Replace `client_00X` (your ID), `HOST_TS_IP` (the host's Tailscale address) and `<user>` (your Linux or WSL username; `whoami` prints it):

```bash
cat > ~/trustfl-client/client.env <<'EOF'
FL_CLIENT_ID=client_00X
FL_COORDINATOR_URL=http://HOST_TS_IP:8100
TRUSTFL_KEYS_DIR=/home/<user>/trustfl-client/keys
ZKP_CEREMONY_DIR=/home/<user>/trustfl-client/zkp
FL_DATASET_DIR_HOST=/home/<user>/data/dataset
FL_MAX_SAMPLES=200
LOCAL_UID=1000
LOCAL_GID=1000
EOF
chmod 600 ~/trustfl-client/client.env
id -u && id -g        # if these are not 1000, put the printed numbers in LOCAL_UID and LOCAL_GID
```

`FL_MAX_SAMPLES` is how many images the client uses per round. Start with 200, and raise it only if the machine has memory to spare.

### 4b. Start the client

Confirm once more that the host answers, then start:

```bash
curl -s http://HOST_TS_IP:8100/health

cd ~/trustfl
docker compose --env-file ~/trustfl-client/client.env -f docker-compose.remote-client.yml up -d
docker compose --env-file ~/trustfl-client/client.env -f docker-compose.remote-client.yml logs -f
```

Press `Ctrl+C` to stop watching the log; the client keeps running in the background.

### 4c. What you should see

1. A message that the dataset was validated, with a count of valid image and annotation pairs.
2. The client registering with the coordinator.
3. Waiting until the other two clients join (up to a few minutes).
4. Round 1 starting: local training, then a message that the update was submitted.

Each round takes roughly 3 to 5 minutes. After the last round the host prints `Training complete`.

## Step 5: Check, stop, restart and troubleshoot

### 5a. Everyday commands

Define a short alias once per terminal so the commands stay readable:

```bash
cd ~/trustfl
alias tfl='docker compose --env-file ~/trustfl-client/client.env -f docker-compose.remote-client.yml'
```

| Task | Command |
| --- | --- |
| Is it running? | `tfl ps` |
| Follow the log | `tfl logs -f` |
| Last 30 log lines | `tfl logs --tail 30` |
| Stop the client | `tfl stop` |
| Start it again | `tfl up -d` |
| Remove the container (keeps key and data) | `tfl down` |

If the host restarts its coordinator, the client waits up to 10 minutes and reconnects on its own. If it still stopped, run `tfl up -d`.

On Windows, keep Docker Desktop running and stop the PC from sleeping while a run is in progress.

### 5b. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `curl` to the host gets no answer | Tailscale off on your machine or the host, or the host is not started | `tailscale status`; reconnect; ask the host owner |
| `docker` not found in Ubuntu (Windows) | WSL integration off | Docker Desktop → Settings → Resources → WSL Integration → enable Ubuntu |
| Build fails or stops halfway | Network drop or disk full | Free space (`df -h`) and run the build command again; it resumes from cache |
| Dataset error mentioning images or annotations | Wrong folder layout or missing `.txt` files | Recheck Step 2b: `images/` and `annotations/` with matching names |
| Error about the ZKP files | Files missing or wrong folder | Recheck Step 2c and the hash |
| Rejected at registration | Your public key is not on the host's allowlist | Send the host your public line again, or confirm the ID and key match |
| Permission error writing files | `LOCAL_UID` or `LOCAL_GID` wrong | Set them to the output of `id -u` and `id -g`, then `tfl up -d` |
| Container is killed or very slow | Not enough memory | Lower `FL_MAX_SAMPLES`; on Windows raise `memory=` in `.wslconfig`, then `wsl --shutdown` |
| The host says the round timed out | Your client was late or offline | Keep the client running; ask the host to raise the round timeout if training is slow |

When you ask for help, send only the last 30 lines of `tfl logs --tail 30`. Do not send `client.env`, your key folder or `private.pem`.

### 5c. When training is finished

The host prints `Training complete` and the client stops. Your dataset and key stay on your machine. To remove what you installed, run `tfl down`, then `docker image rm trustfl-client:local`.
