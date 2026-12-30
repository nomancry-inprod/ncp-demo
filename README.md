<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/y2k-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/y2k-light.png">
    <img src="assets/brand/y2k-light.png" width="280" alt="ncp-demo logo">
  </picture>
</p>

# ncp-demo

Follow one greeting through six local services. [demo.nc](demo.nc) writes `Sawasdee_nc` to the database, saves the result as an object, publishes its path and verifies the delivery metric. NC builds the binaries, manages the processes and checks each HTTP response.

## Quickstart

Use NC **`v0.0.41+`** (which includes [native child process support](https://github.com/nomancry-inprod/nomancry/blob/main/docs/native-processes.md)), Git and a C compiler on PATH. GCC works on Linux and Zig works on Windows. Install `v0.0.41` with Cargo (or via [`setup-nc`](https://github.com/nomancry-inprod/setup-nc)):

```sh
cargo install --locked --git https://github.com/nomancry-inprod/nomancry --tag v0.0.41 --bin nc nc
```

With that compiler on PATH, run:

```sh
git clone https://github.com/nomancry-inprod/ncp-demo.git
cd ncp-demo
nc run --release demo.nc
```

The first run fetches six pinned source revisions from GitHub and compiles them with `nc build --release`. Run the same command again to reuse the executables in `bin/`. No Python installation or external server is required.

## Live Web Dashboard (Port `:7438`)

Launch the live showcase dashboard (scrapes `/health` and `/metrics` every 2s, shows `SecretLease` / `ConnLease` evidence, broker queue state, capability policy, and full assertion trace):

**Linux / macOS:**
```sh
./run.sh
```

**Windows (PowerShell):**
```powershell
.\run.ps1 -Keep
```

**Docker Compose:**
```sh
docker compose up --build
```

Then open **`http://127.0.0.1:7438`** in your browser. Ports `:7432` to `:7437` expose the six pure-`.nc` daemons (`ncp-db`, `ncp-broker`, `ncp-vault`, `ncp-gateway`, `ncp-metrics`, `ncp-storage`).

Expected checks:

```text
PASS  All six services ready
PASS  Gateway denied anonymous access (401)
PASS  Vault issued and revoked a lease
PASS  PUT + GET /kv/greeting = Sawasdee_nc
PASS  Broker delivered /buckets/demo/greeting
PASS  Storage returned Sawasdee_nc
PASS  Metrics demo_delivered = 1
```

## Request flow

```mermaid
sequenceDiagram
    participant D as demo.nc
    participant V as ncp-vault
    participant G as ncp-gateway
    participant B as ncp-db
    participant S as ncp-storage
    participant Q as ncp-broker
    participant M as ncp-metrics
    D->>V: Store temporary DB token and open lease
    V-->>D: Token and lease ID
    D->>G: Register /kv/ then try anonymous GET
    G-->>D: 401 Unauthorized
    loop PUT then GET /kv/greeting
        D->>G: Check method and route
        G-->>D: Approved upstream
        D->>B: Send request with leased token
        B-->>D: Receipt or greeting
    end
    D->>V: Revoke lease
    D->>S: PUT greeting at /buckets/demo/greeting
    D->>Q: PUBLISH object path to greetings
    D->>Q: SUBSCRIBE as group demo
    Q-->>D: Event with object path
    D->>S: GET verified event path
    S-->>D: Sawasdee_nc
    D->>M: SET then GET demo_delivered
    M-->>D: 1
```

The runner checks the gateway's routing decision before calling the DB directly. The DB checks its own bearer token. Revoking the Vault lease closes the lease in Vault. The demo discards the temporary DB token when the run ends.

The runner also acts as the broker subscriber. It checks the event path before reading the object and records a delivery only after the bytes match the DB value.

## How the runner works

- **Build** calls Git and the NC compiler through `proc_exec` with an argument vector and a child working directory. The six revisions are pinned in [demo.nc](demo.nc). Move an existing binary out of `bin/` to force a rebuild.
- **Startup** uses `proc_spawn` to start six loopback services. The runner records each child handle before checking `/health`, including the last service. Each service gets a fresh token and port.
- **HTTP** uses NC sockets for short local requests. Each request is sent in one write because these daemons read one receive per connection.
- **Shutdown** calls `proc_stop` on every owned child on success or failure. NC waits for the children, deletes the temporary data files and removes empty directories with `fs_rmdir`. Failed checks return a nonzero exit code.

## Troubleshooting

- If NC reports an unknown `proc_exec` or `proc_spawn`, check that the first `nc` on PATH is the pinned compiler above. The version string alone cannot distinguish every build.
- To diagnose a build failure, run the reported executable with its arguments in the indicated working directory. Run `git --version` and `nc --version` to check PATH.
- Native Windows uses `CreateProcessW` and Linux uses `posix_spawnp`. The runner passes individual arguments and keeps process-local child tokens. Git and NC must be native executables. Service control requires no command interpreter.
- NC attempts to stop outstanding children on normal program exit. If the runner itself is forcibly terminated, check for remaining child processes before removing the affected run directory.

The [live workflow](.github/workflows/demo.yml) builds the pinned compiler on Windows and Ubuntu and exercises the demo twice.
