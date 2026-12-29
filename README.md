<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/y2k-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/y2k-light.png">
    <img src="assets/brand/y2k-light.png" width="280" alt="ncp-demo logo">
  </picture>
</p>

# ncp-demo

Write a greeting to [ncp-db](https://github.com/nomancry-inprod/ncp-db) and read it back after checking each route with [ncp-gateway](https://github.com/nomancry-inprod/ncp-gateway). Both services run as native processes compiled from NC source. Python drives the HTTP requests using only its standard library.

## Quickstart

Install Git, Python 3.10+, Rust with Cargo (stable), and a C compiler (GCC on Ubuntu or Zig on Windows with the Rust MSVC build tools). Use PowerShell or a Linux terminal. If your Python command is `python3`, substitute it for `python` below.

```sh
git clone https://github.com/nomancry-inprod/ncp-demo.git
cd ncp-demo
python build.py
python demo.py
```

The first build downloads the pinned compiler and service sources from GitHub and Rust dependencies from crates.io. Run `python demo.py` again to reuse the binaries in `bin/`.

After the two listening messages, expect:

```text
PASS  Gateway denied anonymous access (401)
PASS  PUT + GET /kv/greeting = Sawasdee_nc
```

## Request flow

```mermaid
sequenceDiagram
    participant D as demo.py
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

Each run picks two available loopback ports and generates separate disposable tokens. The runner stops its child processes and removes its temporary data on exit. A failed check exits with a nonzero status.

## Troubleshooting

- If the build fails, check `git --version`, `cargo --version` and your C compiler on PATH. The build pins the exact source revisions in [build.py](build.py).
- If startup fails, see the service message immediately above the error. Rebuild both executables after changing revisions.
- Both servers read a small request in one receive. The client sends headers and body in a single write over loopback. This demo is intended for short local requests.
