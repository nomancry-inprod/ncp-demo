<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/y2k-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/y2k-light.png">
    <img src="assets/brand/y2k-light.png" width="280" alt="ncp-demo logo">
  </picture>
</p>

# ncp-demo

Write a greeting to [ncp-db](https://github.com/nomancry-inprod/ncp-db) and read it back after checking each route with [ncp-gateway](https://github.com/nomancry-inprod/ncp-gateway). Both services run as native processes compiled from NC source. [demo.nc](demo.nc) builds the two services, launches them on loopback, sends HTTP requests over NC sockets and checks the JSON responses.

## Quickstart

Install [NC 3.6.0](https://github.com/nomancry-inprod/nomancry#quick-start), Git, and a C compiler on your PATH. Use GCC on Ubuntu or Zig on Windows with Windows PowerShell available. Check that `nc --version` prints `nc 3.6.0` (some systems also use the name `nc` for netcat).

```sh
git clone https://github.com/nomancry-inprod/ncp-demo.git
cd ncp-demo
nc run --release demo.nc
```

The first run fetches pinned revisions of both services from GitHub and compiles them with `nc build --release`. Repeat the same command to reuse the binaries in `bin/`. The demo requires no Python packages or interpreter.

Expected checks:

```text
PASS  Gateway denied anonymous access (401)
PASS  PUT + GET /kv/greeting = Sawasdee_nc
```

## Request flow

```mermaid
sequenceDiagram
    participant D as demo.nc
    participant G as ncp-gateway (Aegis)
    participant B as ncp-db (Strata)
    D->>G: POST /admin/cmd to register /kv/
    D->>G: Anonymous GET /kv/greeting
    G-->>D: 401 Unauthorized
    loop PUT then GET
        D->>G: Check method and path with gateway token
        G-->>D: Approved upstream and lease ID
        D->>B: Send request with DB token
        B-->>D: Write receipt or stored value
    end
```

Aegis v0.2.0 returns a routing decision. The client checks that the destination matches the local Strata instance before sending the request. Strata authenticates separately. This demo exercises a cooperative client on loopback. It does not enforce a network boundary around the database.

## How the runner works

- **Build** uses Git and the installed NC compiler. The two commit IDs live in [demo.nc](demo.nc). Install a different compiler or change a service revision? Move the cached executables out of `bin/` before running again.
- **Startup** picks loopback ports, generates separate temporary tokens and polls both health endpoints. NC uses `proc_run` and `proc_status` with PowerShell on Windows or the system shell on Linux to manage background processes.
- **HTTP checks** require an anonymous 401, an approved destination for each request, the expected key and a matching value. Each short request goes out in one write because these servers read one receive per connection.
- **Shutdown** stops both services and removes the run's temporary files after a pass or a failed check. A failure returns a nonzero exit code. If you interrupt the runner, check for remaining service processes before removing their run directory.

## Troubleshooting

Run `git --version` and `nc --version` from the repo root. For compiler diagnostics, run the failed command printed by the demo in the same terminal. On a machine without a prebuilt compiler, install stable Rust with Cargo and run:

```sh
cargo install --locked --git https://github.com/nomancry-inprod/nomancry --rev 6bd331eeb2215bda79fbd50a2a99e877af917967 --bin nc nc
```

Cargo is only needed to bootstrap NC from source. The [live workflow](.github/workflows/demo.yml) builds that compiler and runs the demo twice.
