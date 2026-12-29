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

Install [NC 3.6.0](https://github.com/nomancry-inprod/nomancry#quick-start), Git, and a C compiler on your PATH. Use GCC on Ubuntu or Zig on Windows with Windows PowerShell available. Check that `nc --version` prints `nc 3.6.0` (some systems also use the name `nc` for netcat).

```sh
git clone https://github.com/nomancry-inprod/ncp-demo.git
cd ncp-demo
nc run --release demo.nc
```

The first run fetches six pinned source revisions from GitHub and compiles them with `nc build --release`. Run the same command again to reuse the executables in `bin/`. No Python installation or external server is required.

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

- **Build** uses Git and the installed compiler. [demo.nc](demo.nc) pins six service commits. Move the affected executable out of `bin/` to rebuild it after changing a revision or compiler.
- **Startup** binds services to temporary loopback ports with separate tokens and checks each engine's identity at `/health`. NC uses the platform shell on Linux and Windows PowerShell on Windows to manage background processes.
- **HTTP** uses NC sockets for short local requests. Each request is sent in one write because these daemons read one receive per connection.
- **Shutdown** stops all started services and clears the temporary run directory after a pass or a failed check. Failures return a nonzero exit code. After a manual interruption, check for remaining service processes before removing their run directory.

## Troubleshooting

Run `git --version` and `nc --version` from the repo root. For compiler diagnostics, run the failed command printed by the demo in the same terminal. On a machine without a prebuilt compiler, install stable Rust with Cargo and run:

```sh
cargo install --locked --git https://github.com/nomancry-inprod/nomancry --rev 6bd331eeb2215bda79fbd50a2a99e877af917967 --bin nc nc
```

Cargo is only needed to bootstrap NC from source. The [live workflow](.github/workflows/demo.yml) builds that compiler and runs the demo twice.
