# Lending a GPU machine to the simulation server

This folder turns a PC with an NVIDIA GPU into an extra machine of the simulation server: users' sessions (desktop with Gazebo and ROS 2) may run on it. Users never connect to it directly; they use the main server, which forwards to the session's machine.

Two parts: what the **owner of the extra PC** does, and what the **owner of the main server** does.

## What it means for your PC

- **What runs:** three containers. The agent (the main server starts and stops sessions through it), a firewall for the sessions and, if your PC is not on the main server's network, Tailscale. Sessions are containers started from the session image, built on your PC.
- **What the main server can reach:** only the agent (port 8001) and the ports of the sessions running on your PC. Nothing else of your PC or your network.
- **What your PC can reach:** nothing of the main server's network. With Tailscale it joins the server owner's private network as a tagged machine, but the access rules (`tailscale-policy.hujson`) let it reach nothing. You need no Tailscale account.
- **Your network:** not shared. The agent and the sessions only listen on the Tailscale address (or the LAN address you give, on the same network). Sessions cannot connect to your network or to the Internet (firewall); only to Cloudflare's TURN, for the video.
- **Resources:** sessions use what you allow (default: all CPUs but 2, all RAM but 4 GB, and the GPU). Each session's video goes out through your Internet upload: about 2–8 Mbit/s per open desktop.
- **Trust:** whoever has root on this PC can see the sessions running on it. Users' files are stored on the PC where they first saved them.

## Owner of the extra PC

Ubuntu 24.04 with an NVIDIA GPU (8 GB or more). About 30 GB of disk for the images.

### 1. Install the NVIDIA driver, Docker and the NVIDIA Container Toolkit (once)

```bash
sudo ubuntu-drivers install && sudo reboot
nvidia-smi    # after the reboot: shows the GPU
```

Docker Engine (from docs.docker.com/engine/install/ubuntu):

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER    # then log out and in again
```

NVIDIA Container Toolkit (from docs.nvidia.com/datacenter/cloud-native/container-toolkit):

```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#' | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all ubuntu nvidia-smi    # shows the GPU from a container
```

### 2. Get the code

```bash
git clone https://github.com/guillemfustier/cloud-computing-presentation.git
cd cloud-computing-presentation/90-SERVER
```

(While this is not merged into `main` yet: `git checkout develop-server`. If the repository is private, the server owner must give you read access.)

### 3. Only if your PC is NOT on the main server's network

The server owner gives you a Tailscale key (`tskey-auth-...`). Put it in `node/.env`:

```bash
echo "SIM_TAILSCALE_AUTHKEY=tskey-auth-..." >> node/.env && chmod 600 node/.env
```

If this PC already runs Tailscale for your own use, say so to the server owner first: two Tailscale networks on one PC have not been tried with this setup.

### 4. Set it up

Choose a short name (lowercase letters, digits, dashes), for example your name:

```bash
scripts/node-setup.sh <name>                 # with Tailscale (step 3)
scripts/node-setup.sh <name> 192.168.1.50    # same network as the main server: your PC's LAN IP
```

It checks the GPU, builds the session images (10–20 minutes the first time), starts everything and prints a line like `scripts/add-node.sh <name> http://100.x.y.z:8001 <token>`. **Send that line privately to the server owner** (the token lets the main server control the agent).

Everything starts again by itself after a reboot.

### Day to day

| What | How (from `90-SERVER`) |
|---|---|
| Leave more for yourself | Add `SIM_CPU_BUDGET=6` and/or `SIM_MEMORY_BUDGET_MB=8000` to `node/.env`, then `docker compose -f node/compose.yaml up -d` |
| Pause (e.g. to play) | Ask the server owner to disable your machine (`scripts/add-node.sh --disable <name>`): running sessions end normally and no new ones come. Or `docker compose -f node/compose.yaml stop` (sessions on it stop working) |
| Resume | `docker compose -f node/compose.yaml --profile tailscale up -d` (without `--profile tailscale` on the same network) |
| Update | `git pull`, then `scripts/node-setup.sh <name>` again (keeps the token) |
| Leave for good | Tell the server owner, then `docker compose -f node/compose.yaml --profile tailscale down -v` and `docker image rm sim-desktop:0.4 selkies-ros sim-orchestrator:0.5 sim-egress:0.2` |
| Something wrong | `docker logs sim-agent`, `docker logs sim-tailscale` |

## Owner of the main server

### Once: Tailscale

1. Tailscale admin console → **Access controls**: paste [`tailscale-policy.hujson`](tailscale-policy.hujson) (merge it if you already have rules). It defines the tags and lets the main server reach only the agents and session ports, and the extra machines reach nothing.
2. **Settings → Keys → Generate auth key**: reusable off, ephemeral off, tag `tag:gpu-main`. Put it in `90-SERVER/.env` as `SIM_TAILSCALE_AUTHKEY=...` and run `docker compose --profile tailscale up -d tailscale`.

The main server must also have Cloudflare's TURN configured (`SIM_CF_TURN_KEY_ID`): the video of sessions on other machines goes through it.

### For each extra PC outside your network

1. **Settings → Keys → Generate auth key**: reusable off, ephemeral off, pre-approved, tag `tag:gpu-node`. Send it privately to the PC's owner (step 3 above). It only lets one machine join, tagged, with the rules above.
2. When they send you the line from step 4, run it from `90-SERVER`: `scripts/add-node.sh <name> http://100.x.y.z:8001 <token>`.

On your own network no Tailscale is needed: they run `scripts/node-setup.sh <name> <their LAN IP>`.

`scripts/add-node.sh` alone lists the machines; Grafana shows them in "GPU nodes". To take one out: `scripts/add-node.sh --disable <name>`, wait until it has no sessions, then `scripts/add-node.sh --remove <name>`, and remove it in Tailscale's Machines page.

How it works inside: [`../orchestrator/README.md`](../orchestrator/README.md#extra-gpu-machines).
