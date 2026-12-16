> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Security](SECURITY.md)

# Multi-node (master / slave)

One NexusPanel installation can run game servers on several machines. The **master** carries the panel, the database
and billing. **Slaves** only provide compute: they have no web panel and no database, and they are reachable solely
through a WireGuard tunnel to the master. Organizations pick a **region** when they create a server — like regions at
a hosting provider.

A single-host installation is unaffected: without the `multinode` profile nothing changes, the master is simply the
only node in the region "Standard".

## Concepts

| Term | Meaning |
|---|---|
| **Region** | What organizations see and choose (e.g. "Nürnberg"). Contains one or more nodes. |
| **Node** | One Docker host. The master is the local node. Within a region the panel places a new server on the online node with the most free RAM. |
| **Org quota** | `max_cpu_cores`, `max_ram_mb`, `max_containers` — counted across **all** regions together. |
| **Allowed regions** | Per organization, set by the super-admin. New organizations get the default region. |
| **Node capacity** | Optional per-node limit (0 = none). Nodes are never over-committed. |

## Setting it up

### 1. Master

In the master's `.env`:

```bash
WG_ENDPOINT=panel.example.com:51820   # public address of the master, UDP
WG_API_SECRET=$(openssl rand -hex 32) # shared secret backend <-> wg service
WG_PORT=51820
WG_SUBNET=10.77.0.0/24
```

Open UDP `WG_PORT` in the firewall, then:

```bash
docker compose --profile multinode up -d --build
# or: sudo ./install.sh master
```

This starts the additional `wg` service. Back up its volume (`wg_data`): it holds the master key. If it is lost, every
slave needs a new configuration file.

### 2. Create the slave in the panel

*Admin → Regionen & Nodes*: create a region if needed, then **+ Node**. Enter a name, the machine's capacity and the
address players use to reach it. The panel hands out `<name>.conf` — **once**. It contains the slave's private key;
whoever has the file *is* that node. If it is lost or leaked, use "Neue Konfiguration erzeugen" (the old file becomes
invalid).

### 3. Install the slave

On the new machine (Docker **28 or newer**, `wireguard-tools` and `iptables` installed), in a checkout of this repository:

```bash
sudo ./install.sh slave /path/to/<name>.conf
```

The script creates the game network with the subnet assigned by the master (trusting only the tunnel interface for
direct access to container addresses), writes `/etc/wireguard/nexus.conf` — keeping only known keys from the file and
adding a firewall chain `NEXUS-FWD` that comes and goes with the tunnel —, orders the tunnel after Docker, enables
`wg-quick@nexus` and starts
`slave/docker-compose.yml` (Docker socket proxy bound to the tunnel address only, plus `mc-router`). After about
30 seconds the node shows as **Online** in the panel. Delete the `.conf` afterwards.

The installer also builds the local game images (`./install.sh images`, see [Deployment](DEPLOYMENT.md#local-game-images)) —
templates such as Space Engineers use an image that exists in no registry and must be built **on every node** that is
to run them. `NEXUS_SKIP_IMAGES=1` skips the build; without the image the panel refuses to create such a server on
that node (`409 IMAGE_UNAVAILABLE`). Only `install.sh`, `slave/` and `images/` are needed on the slave.

The slave survives a reboot: Docker starts before the tunnel exists, so the socket proxy cannot bind its tunnel
address at boot; the tunnel's `PostUp` therefore recreates the slave's containers every time it comes up.

### 4. Allow regions

*Admin → Organisationen → (org) → Limits*: tick the regions the organization may use. Removing a region never touches
running servers — it only blocks new servers and moves into it.

## Moving servers

- **To another region** (same organization): *Server → Umziehen*. The server is stopped, its volumes are streamed to
  the target node and verified (file count and byte total), then it is started there. If anything fails before the
  switch, the target is cleaned up and the server keeps running where it was. The source volumes stay for 7 days as a
  safety net. Host ports are kept where free on the target, otherwise reassigned.
- **To another organization**: *Server → Übertragen* (as before). The target organization must be allowed to use the
  region the server is in — otherwise move it to a shared region first.

Backups are always stored on the master, so they survive moves and can be restored onto any node.

## Player traffic

Each slave runs its own `mc-router` on 25565; other games use ports published on the node (`public_host`).

**Minecraft hostnames work without DNS changes.** Server addresses (`sv-….<domain>`) normally resolve to the master.
For every hostname-routed server on a slave the panel registers a route in the master's `mc-router` that forwards to
the slave's `mc-router` (`<public_host>:25565`), which then picks the container by the same hostname
(`services/mc_routes.py`, reconciled every 30 s, so it survives an `mc-router` restart). Game traffic for such a
server therefore passes through the master. To avoid that hop, point the server's DNS record directly at the slave —
the forward is then simply unused. A node without `public_host` gets no forwards.

Games on plain published ports (UDP etc.) are reached at the node's own address; the server page shows it.

## How it works

```mermaid
flowchart LR
    subgraph Master
        BE[backend] -->|"tcp wg:20000+id (Docker)"| WG[wg service<br/>NET_ADMIN]
        BE -->|"SOCKS5 wg:1080 (RCON)"| WG
        BE -->|"PUT /peers (desired state)"| WG
    end
    subgraph Slave
        SP[docker-socket-proxy<br/>bound to tunnel IP]
        GC[game containers<br/>10.78.id.0/24]
    end
    WG <-->|WireGuard, slave dials in| SP
    WG <-.->|routed game subnet| GC
    Players -->|direct, public IP| GC
```

- The backend has **no** network privileges. Only the `wg` service has `NET_ADMIN`; it forwards the backend's Docker
  and RCON connections into the tunnel.
- The slave dials the master (works behind NAT, `PersistentKeepalive`). Inside the `wg` container, nothing new is
  accepted from the tunnel — only replies. A compromised slave cannot reach the panel, the `wg` API or another slave.
- A heartbeat pings every node every 30 s. An unreachable node is marked offline, super-admins are notified, and
  server actions on it fail fast with `503 NODE_OFFLINE`. Its servers keep running.

## Verified on real hardware (2026-11-12)

One master–slave pair (Docker 29 on both, slave on Debian 12 with an existing host WireGuard and firewall) was set up
with `install.sh slave` and exercised:

- Tunnel handshake, node turns online within 30 s, Docker event listener starts for the node.
- From containers on the slave (three different Docker networks) the slave's Docker API, the master's tunnel address
  and the `wg` management API are **not** reachable; the port is closed from the internet; the master reaches it.
- Server created in the slave's region: CPU and memory limit applied, live stats and RCON (through the SOCKS relay)
  work, `mc-router` label set, and the server answers under its panel hostname through the master's forward.
- Move slave → master and back: file count, size and checksums of unchanged files identical; the stale volume on the
  return target was emptied first.

A slave reboot (2026-11-26) exposed a start-order bug — the socket proxy came up without network and the node stayed
offline; fixed on 2026-11-30 (`--force-recreate` in `PostUp`) and verified on the same machine. Servers that were
running on the node are picked up again, including ones the panel had marked *error* during the outage.

Not exercised yet: a move of a large world and players joining through the slave's `mc-router`.

## Limits of this first stage

- HTTP domains (Traefik) and Python runners exist only in the master's region.
- The HTTP command channel (`rcon.protocol: http`) is not available on slaves; `source` and `stdin` are.
- No live migration, no automatic failover, no shared storage. A move means downtime for that server.
- Up to 254 nodes (node IDs are not reused).
- A server on an unreachable node cannot be deleted or controlled until the node is back.
- If the backend restarts during a move, the server is released as *stopped* at its old location; start it again there.
- A compromised **master** is root on every slave — as it already is on its own host. See [Security](SECURITY.md).

## Settings

| `.env` | Default | Meaning |
|---|---|---|
| `WG_ENDPOINT` | – | Public `host:port` of the master. Empty = multi-node off. |
| `WG_API_SECRET` | – | Shared secret, at least 24 characters. Empty = multi-node off. |
| `WG_PORT` | `51820` | UDP port published on the master. |
| `WG_SUBNET` | `10.77.0.0/24` | Tunnel network; the master gets the first address. |
| `WG_NODE_SUBNET_TEMPLATE` | `10.78.{id}.0/24` | Game network per slave. |
| `WG_PROXY_HOST` | `wg` | Hostname of the `wg` service as seen by the backend. |
