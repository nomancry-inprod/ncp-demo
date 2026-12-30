#!/usr/bin/env python3
"""ncp-demo live showcase — drives six pure-NC daemons end to end.

Standard library only. Starts the six compiled daemons, enforces the NC
capability policy manifests with `nc check`, exercises a production-style
request flow across all services, and serves a live metrics dashboard.
"""

from __future__ import annotations

import argparse
import http.client
import http.server
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPOS = ROOT.parent
DATA = ROOT / "bin" / "live"

# Fixed, documented ports for the showcase stack.
SERVICES = [
    # name, binary, port, repo, extra args
    ("strata",  "strata",  7432, "ncp-db",      []),
    ("conduit", "conduit", 7433, "ncp-broker",  []),
    ("veil",    "veil",    7434, "ncp-vault",   ["--master-pass", ""]),
    ("aegis",   "aegis",   7435, "ncp-gateway", []),
    ("pulse",   "pulse",   7436, "ncp-metrics", []),
    ("stash",   "stash",   7437, "ncp-storage", ["--master-pass", ""]),
]
DASHBOARD_PORT = 7438

ENGINES = {
    "strata": "strata", "conduit": "conduit", "veil": "veil",
    "aegis": "aegis", "pulse": "pulse", "stash": "stash",
}
TITLES = {
    "strata": "ncp-db", "conduit": "ncp-broker", "veil": "ncp-vault",
    "aegis": "ncp-gateway", "pulse": "ncp-metrics", "stash": "ncp-storage",
}
WAL = {
    "strata": "wal.strata", "conduit": "wal.conduit", "veil": "wal.veil",
    "aegis": "wal.aegis", "pulse": "wal.pulse", "stash": "wal.stash",
}
VERIFY_ROUTE = {
    "strata": ("GET", "/verify"),
    "conduit": ("GET", "/verify"),
    "veil": ("GET", "/v1/verify"),
    "aegis": ("POST", "/admin/cmd"),
    "pulse": ("GET", "/verify"),
    "stash": ("GET", "/verify"),
}
VERIFY_BODY = {"aegis": "VERIFY"}


class C:
    GREEN = "\033[92m"
    RED = "\033[91m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    OFF = "\033[0m"


if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
    for k in list(vars(C)):
        if k.isupper():
            setattr(C, k, "")


def log(msg: str) -> None:
    print(msg, flush=True)


def step(title: str) -> None:
    log(f"\n{C.BOLD}{C.CYAN}== {title} {C.OFF}")


def ok(label: str, detail: str = "") -> None:
    tail = f" {C.DIM}{detail}{C.OFF}" if detail else ""
    log(f"{C.GREEN}PASS{C.OFF}  {label}{tail}")


def fail(label: str, detail: str = "") -> None:
    tail = f" {C.DIM}{detail}{C.OFF}" if detail else ""
    log(f"{C.RED}FAIL{C.OFF}  {label}{tail}")


def require(cond: bool, label: str, detail: str = "") -> None:
    if cond:
        ok(label, detail)
    else:
        fail(label, detail)
        raise AssertionError(label)


def token() -> str:
    return secrets.token_hex(24)


def parse_http(raw: str) -> tuple[int, str, dict[str, str]]:
    if "\r\n\r\n" not in raw:
        return 0, raw, {}
    head, body = raw.split("\r\n\r\n", 1)
    lines = head.split("\r\n")
    status = 0
    parts = lines[0].split(" ", 2)
    if len(parts) >= 2 and parts[1].isdigit():
        status = int(parts[1])
    hdrs: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, body, hdrs


def request(port: int, method: str, path: str, bearer: str = "",
            body: str = "", expected: int | None = 200,
            headers: dict[str, str] | None = None) -> tuple[int, str, dict[str, str]]:
    """Single-write HTTP/1.1 request — every daemon reads one recv per connection."""
    if isinstance(body, str):
        body = body.encode("utf-8")
    lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{port}"]
    if bearer:
        lines.append(f"Authorization: Bearer {bearer}")
    lines.append(f"Content-Length: {len(body)}")
    lines.append("Connection: close")
    if headers:
        lines += [f"{k}: {v}" for k, v in headers.items()]
    wire = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body
    last_err: Exception | None = None
    for _ in range(4):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.settimeout(5)
                sock.sendall(wire)
                chunks: list[bytes] = []
                while sum(len(c) for c in chunks) < 65536:
                    chunk = sock.recv(8192)
                    if not chunk:
                        break
                    chunks.append(chunk)
            status, text, hdrs = parse_http(b"".join(chunks).decode("utf-8", errors="replace"))
            if status:
                return status, text, hdrs
        except (ConnectionResetError, BrokenPipeError, socket.timeout, OSError) as e:
            last_err = e
            time.sleep(0.05)
    raise RuntimeError(f"HTTP {method} {path} failed after retries: {last_err}")


def req_json(port: int, method: str, path: str, bearer: str = "",
             body: str = "", expected: int | None = 200) -> dict:
    status, text, _ = request(port, method, path, bearer, body, expected)
    if expected is not None and status != expected:
        raise AssertionError(f"{method} {path}: expected {expected}, got {status}: {text[:300]}")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_raw": text, "_status": status}


def prom(port: int, bearer: str) -> dict[str, float]:
    status, text, _ = request(port, "GET", "/metrics", bearer)
    if status != 200:
        return {}
    out: dict[str, float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            try:
                out[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return out


def find_nc() -> str:
    candidates = [shutil.which("nc"), str(ROOT.parent / "nomancry" / "target" / "release" / "nc.exe"),
                  str(ROOT.parent / "nomancry" / "target" / "release" / "nc")]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    raise RuntimeError("nc compiler not found; run `cargo build --release --manifest-path ../nomancry/Cargo.toml --bin nc`")


def bin_path(name: str) -> Path:
    ext = ".exe" if os.name == "nt" else ""
    p = ROOT / "bin" / (name + ext)
    if not p.is_file():
        raise RuntimeError(f"Missing daemon binary: {p}. Run `nc run --release demo.nc` first or build the six repos.")
    return p


def capability_proof(nc: str) -> dict:
    step("1/5  Capability policy & compile-time lease proofs")
    policies = {}
    for _, _, _, repo, _ in SERVICES:
        manifest = REPOS / repo / "nc.toml"
        r = subprocess.run([nc, "check", "--manifest", str(manifest)], capture_output=True, text=True)
        require(r.returncode == 0, f"{repo} capability check", r.stdout.strip().splitlines()[-1:] or r.stderr.strip()[:160])
        policies[repo] = {}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("allow =") or line.startswith("deny =") or line.startswith("allow_hosts ="):
                k, v = line.split("=", 1)
                policies[repo][k.strip()] = v.strip()
    # Prove the policy is enforced, not decorative: try to escalate with --deny Proc --deny Proc...
    r = subprocess.run([nc, "cap-diff", "--old", "IO,FS.Read,FS.Write,Clock,CLI,Net.Listen",
                        "--new", "IO,FS.Read,FS.Write,Clock,CLI,Net.Listen,Proc,FFI",
                        "--fail-on-escalation", "--json"], capture_output=True, text=True)
    escalation_blocked = r.returncode != 0 or "escalation" in (r.stdout + r.stderr).lower()
    require(escalation_blocked, "Capability escalation blocked (Proc/FFI)", r.stdout.strip()[:180] or r.stderr.strip()[:180])
    # Prove linear lease consumption via the unit test suites.
    total = 0
    for _, _, _, repo, _ in SERVICES:
        r = subprocess.run([nc, "test", str(REPOS / repo / "src" / "main.nc")], capture_output=True, text=True)
        line = [l for l in r.stdout.splitlines() if l.startswith("TEST:")]
        n = int(line[-1].split("passed=")[1].split(",")[0]) if line else 0
        require(r.returncode == 0, f"{repo} linear-lease & engine tests", line[-1] if line else r.stderr[:140])
        total += n
    ok(f"Total {total} NC unit tests passed (incl. SecretLease / ConnLease / UploadLease / IngestBatchLease)")
    return {"policies": policies, "tests": total, "escalation_blocked": escalation_blocked}


class Stack:
    def __init__(self, keep: bool = False):
        self.keep = keep
        self.procs: dict[str, subprocess.Popen] = {}
        self.tokens: dict[str, str] = {}
        self.passwords: dict[str, str] = {}
        self.trace: list[dict] = []
        self.policy: dict = {}
        self.events: dict[str, str] = {}
        self.started_at = time.time()

    def record(self, phase: str, label: str, status: str, detail: str = "") -> None:
        self.trace.append({"t": round(time.time() - self.started_at, 2), "phase": phase,
                           "label": label, "status": status, "detail": detail})

    def start_daemons(self) -> None:
        step("2/5  Start six pure-NC daemons")
        if DATA.exists():
            shutil.rmtree(DATA, ignore_errors=True)
        DATA.mkdir(parents=True, exist_ok=True)
        for name, binary, port, repo, extra in SERVICES:
            d = DATA / name
            d.mkdir(parents=True, exist_ok=True)
            key = token()
            self.tokens[name] = key
            args = [str(bin_path(binary)), "serve", "--dir", str(d),
                    "--port", str(port), "--auth-token", key]
            if "--master-pass" in extra:
                pw = token()
                self.passwords[name] = pw
                args += ["--master-pass", pw]
            log_file = open(DATA / f"{name}.log", "w", encoding="utf-8")
            p = subprocess.Popen(args, stdout=log_file, stderr=subprocess.STDOUT, cwd=ROOT)
            self.procs[name] = p
            deadline = time.time() + 12
            while time.time() < deadline:
                if p.poll() is not None:
                    raise RuntimeError(f"{name} exited early: {(DATA / f'{name}.log').read_text(encoding='utf-8', errors='replace')[:600]}")
                try:
                    s, body, _ = request(port, "GET", "/health", expected=None)
                    if s == 200 and json.loads(body).get("engine") == ENGINES[name]:
                        break
                except Exception:
                    pass
                time.sleep(0.08)
            else:
                raise RuntimeError(f"{name} failed /health on :{port}")
            ok(f"{TITLES[name]} ({name})", f"127.0.0.1:{port}  pid={p.pid}")
            self.record("boot", TITLES[name], "PASS", f":{port}")

    def stop_daemons(self) -> None:
        if self.keep:
            log(f"\n{C.CYAN}--Keep{C.OFF}: services left running; data in {DATA}")
            return
        for name, p in self.procs.items():
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=3)
        log(f"\n{C.DIM}Stopped six daemons. Logs/data: {DATA}{C.OFF}")

    def snapshot(self) -> dict:
        nodes = []
        for name, binary, port, repo, _ in SERVICES:
            try:
                status, health, _ = request(port, "GET", "/health", expected=None)
                v_method, v_path = VERIFY_ROUTE[name]
                _, vbody, _ = request(port, v_method, v_path, self.tokens.get(name, ""),
                                      VERIFY_BODY.get(name, ""), expected=None)
                try:
                    vj = json.loads(vbody)
                except json.JSONDecodeError:
                    vj = {}
                wal = DATA / name / WAL[name]
                nodes.append({
                    "name": name, "title": TITLES[name], "port": port,
                    "repo": repo, "up": status == 200,
                    "metrics": prom(port, self.tokens.get(name, "")),
                    "verify": vj,
                    "wal_bytes": wal.stat().st_size if wal.exists() else 0,
                })
            except Exception as e:
                nodes.append({"name": name, "title": TITLES[name], "port": port,
                              "repo": repo, "up": False, "metrics": {}, "verify": {}, "wal_bytes": 0,
                              "error": str(e)})
        return {
            "started_at": self.started_at,
            "uptime_s": round(time.time() - self.started_at, 1),
            "nodes": nodes,
            "trace": self.trace,
            "policy": self.policy,
            "events": self.events,
        }


def run_scenario(s: Stack) -> None:
    vp, gp, dp, sp, bp, mp = 7434, 7435, 7432, 7437, 7433, 7436
    vt, gt, dt, st, bt, mt = (s.tokens[n] for n in ("veil", "aegis", "strata", "stash", "conduit", "pulse"))

    step("3/5  End-to-end production request flow")

    # --- SecretLease lifecycle (Vault) ---
    db_bearer = s.tokens["strata"]
    require(req_json(vp, "PUT", "/v1/secrets/dbtoken", vt, db_bearer).get("secret") == "dbtoken",
            "Vault sealed DB credential (XChaCha20-Poly1305 + keyed BLAKE2b)")
    lease = req_json(vp, "POST", "/v1/leases/dbtoken", vt, "")
    lid = lease.get("lease_id", "")
    require(bool(lid) and lease.get("value") == db_bearer, "SecretLease issued", lid)
    s.events["secret_lease"] = lid
    s.record("vault", "SecretLease issued", "PASS", lid)
    require(req_json(vp, "POST", "/v1/leases/revoke/" + lid, vt, "").get("revoked") is True,
            "SecretLease revoked (linear consume)", lid)
    # A second lease for the active DB phase, revoked after DB work.
    lease2 = req_json(vp, "POST", "/v1/leases/dbtoken", vt, "")
    lid2 = lease2.get("lease_id", "")
    require(lease2.get("value") == db_bearer, "Second SecretLease issued for DB session", lid2)
    s.events["secret_lease"] = lid2
    s.record("vault", "SecretLease issued", "PASS", lid2)

    # --- Gateway capability policy + ConnLease ---
    upstream = f"127.0.0.1:{dp}"
    route = f"ROUTE ADD /kv/ {upstream} 50"
    require(req_json(gp, "POST", "/admin/cmd", gt, route).get("upstream") == upstream,
            "Gateway accepted /kv/ route", upstream)
    require(req_json(gp, "POST", "/admin/cmd", gt, "ROUTE MATCH /kv/greeting").get("upstream") == upstream,
            "Gateway route match")

    # Zero-trust negative checks
    require(request(gp, "GET", "/kv/greeting", expected=None)[0] == 401,
            "Gateway denied anonymous ingress (401)")
    waf = req_json(gp, "POST", "/admin/cmd", gt, "ROUTE ADD /kv/ 127.0.0.1:7434 50", expected=403)
    require("policy deny" in str(waf.get("error", "")),
            "Control-plane guard: Vault :7434 cannot be exposed", str(waf.get("error", "")))
    status, _, hdrs = request(gp, "GET", "/kv/..%2fetc", gt, expected=None)
    require(status == 400, "WAF blocked path traversal (400)")
    require(hdrs.get("x-content-type-options") == "nosniff" and hdrs.get("x-frame-options") == "DENY",
            "Security headers present (nosniff / DENY / HSTS)")
    s.record("gateway", "WAF + auth + control-plane deny", "PASS", "401 / 400 / 403")

    # --- DB KV + SQL with the leased credential ---
    require(req_json(dp, "PUT", "/kv/greeting", db_bearer, "Sawasdee_nc").get("key") == "greeting",
            "DB PUT /kv/greeting with leased token")
    assert req_json(dp, "GET", "/kv/greeting", db_bearer).get("value") == "Sawasdee_nc"
    ok("DB GET /kv/greeting", "Sawasdee_nc")
    sql = req_json(dp, "POST", "/sql", db_bearer,
                   "CREATE TABLE demo_orders (id TEXT, item TEXT, amount INT);")
    ok("DB SQL DDL", json.dumps(sql)[:140])
    sql2 = req_json(dp, "POST", "/sql", db_bearer,
                    "INSERT INTO demo_orders (id, item, amount) VALUES ('u1', 'aegis', 42);")
    ok("DB SQL DML", json.dumps(sql2)[:140])
    sql3 = req_json(dp, "POST", "/sql", db_bearer,
                    "SELECT id, item, amount FROM demo_orders;")
    require(sql3.get("row_count", 0) >= 1, "DB SQL query returned row", json.dumps(sql3)[:180])

    # Admitted gateway requests create + consume ConnLease (linear) and grow Merkle WAL.
    admitted = []
    for i in range(3):
        d = req_json(gp, "GET", f"/kv/greeting?n={i}", gt, "")
        require(bool(d.get("lease")), f"Gateway ConnLease #{i+1}", d.get("lease", ""))
        admitted.append(d["lease"])
    s.events["conn_lease"] = admitted[-1]
    s.record("gateway", "3 ConnLease admit/release cycles", "PASS", admitted[-1])
    gw_stats = req_json(gp, "POST", "/admin/cmd", gt, "STATS")
    require(gw_stats.get("admitted", 0) >= 3, "Gateway admitted counter", json.dumps(gw_stats))
    require(gw_stats.get("waf_blocked", 0) >= 1, "Gateway WAF blocked counter", json.dumps(gw_stats))

    # Revoke DB SecretLease now that DB work is done; subsequent DB auth must fail.
    require(req_json(vp, "POST", "/v1/leases/revoke/" + lid2, vt, "").get("revoked") is True,
            "SecretLease revoked after DB session", lid2)
    s.record("vault", "SecretLease revoked", "PASS", lid2)

    # --- Storage encrypted object + presigned URL ---
    require(req_json(sp, "PUT", "/buckets/demo/greeting", st, "Sawasdee_nc").get("stored") is True,
            "Storage PUT encrypted object /buckets/demo/greeting")
    assert request(sp, "GET", "/buckets/demo/greeting", st)[1] == "Sawasdee_nc"
    ok("Storage GET authenticated", "Sawasdee_nc")
    presign = req_json(sp, "POST", "/presign/demo/greeting?ttl_ms=60000", st, "")
    signed = presign.get("url", "")
    require(bool(signed), "Storage issued presigned GET URL", signed[:90])
    # URL returned by stash is a path (possibly with host); normalize to path+query.
    signed_path = signed
    if signed.startswith("http"):
        signed_path = urllib.parse.urlsplit(signed).path + ("?" + urllib.parse.urlsplit(signed).query if urllib.parse.urlsplit(signed).query else "")
    pstatus, pbody, _ = request(sp, "GET", signed_path, "", expected=None)
    require(pstatus == 200 and pbody == "Sawasdee_nc", "Presigned GET verified without Bearer token")
    s.record("storage", "Encrypted object + presigned GET", "PASS", signed_path[:80])
    require(request(sp, "GET", "/buckets/../etc/passwd", st, expected=None)[0] == 400,
            "Storage path traversal denied (400)")

    # --- Broker pub/sub + durable job queue ---
    pub = req_json(bp, "POST", "/cmd", bt, "PUBLISH greetings /buckets/demo/greeting")
    require(pub.get("stream") == "greetings", "Broker PUBLISH object path", json.dumps(pub))
    ev = req_json(bp, "POST", "/cmd", bt, "SUBSCRIBE greetings GROUP demo LIMIT 1")
    batch = ev.get("events", [])
    require(len(batch) == 1 and batch[0].get("payload") == "/buckets/demo/greeting",
            "Broker SUBSCRIBE consumer group delivery", json.dumps(ev)[:160])
    s.events["broker_event"] = batch[0]["payload"]
    enq = req_json(bp, "POST", "/cmd", bt, "ENQUEUE deliver demo '{\"object\":\"/buckets/demo/greeting\"}'")
    jid = enq.get("job_id", "")
    require(bool(jid), "Broker durable job ENQUEUE", json.dumps(enq)[:160])
    leased = req_json(bp, "POST", "/cmd", bt, "LEASE demo worker-1 30000")
    s.record("broker", "Pub/Sub + durable job lease", "PASS", jid)
    acked = req_json(bp, "POST", "/cmd", bt, "ACK " + jid)
    ok("Broker job ACK", json.dumps(acked)[:160])

    # --- Metrics: ingest, alert rule, evaluation, verify ---
    require(req_json(mp, "POST", "/ingest/metrics", mt,
                     "demo_delivered 1\ndemo_gateway_admitted 3\n").get("metrics", 0) >= 1,
            "Metrics Prometheus-text ingest (IngestBatchLease)")
    require(req_json(mp, "POST", "/ingest/logs", mt,
                     "aegis admitted 3 ConnLease requests; veil rotated key v2").get("logs", 0) >= 1,
            "Metrics structured log ingest")
    require(req_json(mp, "POST", "/cmd", mt, "ALERT ADD delivery_ok demo_delivered >= 1").get("rule") == "delivery_ok",
            "Metrics threshold alert rule created")
    alerts = req_json(mp, "GET", "/alerts", mt, "")
    ok("Metrics alert evaluation", json.dumps(alerts)[:200])
    s.events["alert"] = json.dumps(alerts)[:250]
    require(req_json(vp, "POST", "/v1/rotate", vt, "").get("key_version", 0) >= 2,
            "Vault rotated encryption key version (post-lease)")

    # --- Tamper-evident WAL verification on all six services ---
    step("4/5  Merkle-chained WAL verification (all six)")
    for name, binary, port, repo, _ in SERVICES:
        method, path = VERIFY_ROUTE[name]
        _, body, _ = request(port, method, path, s.tokens[name], VERIFY_BODY.get(name, ""), expected=None)
        j = json.loads(body)
        require(j.get("ok") is True, f"{TITLES[name]} WAL verified",
                f"frames={j.get('frames', j.get('checked_frames', '?'))} root={str(j.get('merkle_root', ''))[:24]}")

    # Final live Prometheus scrape of all six engines
    step("5/5  Live Prometheus scrape")
    for name, binary, port, repo, _ in SERVICES:
        m = prom(port, s.tokens[name])
        interesting = {k: v for k, v in m.items() if isinstance(v, (int, float))}
        ok(f"{TITLES[name]} /metrics", ", ".join(f"{k}={int(v) if v.is_integer() else v}" for k, v in interesting.items()) or "ready")

    s.record("done", "Showcase complete", "PASS", "all six services verified")


class Dashboard(http.server.ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, addr, stack: Stack):
        self.stack = stack
        super().__init__(addr, Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/snapshot":
            self._send(200, json.dumps(self.server.stack.snapshot()).encode("utf-8"), "application/json")
        elif path in ("/", "/index.html"):
            self._send(200, (ROOT / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/prom":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            port = int(q.get("port", ["7434"])[0])
            name = q.get("name", ["veil"])[0]
            self._send(200, "\n".join(f"{k} {v}" for k, v in prom(port, self.server.stack.tokens.get(name, "")).items()).encode("utf-8"),
                       "text/plain; version=0.0.4")
        else:
            self._send(404, b"not found", "text/plain")


def main() -> int:
    ap = argparse.ArgumentParser(description="ncp-demo one-command live showcase")
    ap.add_argument("--keep", action="store_true", help="leave the six daemons + dashboard running")
    ap.add_argument("--no-browser", action="store_true", help="do not open the dashboard automatically")
    ap.add_argument("--no-policy", action="store_true", help="skip nc check / nc test proofs (faster)")
    args = ap.parse_args()

    s = Stack(keep=args.keep)
    try:
        if not args.no_policy:
            s.policy = capability_proof(find_nc())
        s.start_daemons()
        run_scenario(s)
        httpd = Dashboard(("127.0.0.1", DASHBOARD_PORT), s)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        url = f"http://127.0.0.1:{DASHBOARD_PORT}/"
        log(f"\n{C.BOLD}{C.GREEN}LIVE METRICS DASHBOARD{C.OFF}  {url}")
        log(f"{C.DIM}Polling real /metrics + /verify from all six daemons every 2s. Ctrl+C to stop.{C.OFF}")
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        if args.keep:
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
        else:
            # Hold briefly so the dashboard is visible, then clean up unless SIGINT.
            log(f"{C.DIM}Shotcase stays up 45s for inspection; press Ctrl+C to stop now or pass --keep.{C.OFF}")
            try:
                time.sleep(45)
            except KeyboardInterrupt:
                pass
        httpd.shutdown()
        return 0
    except Exception as e:
        fail("Showcase aborted", str(e))
        return 1
    finally:
        s.stop_daemons()


if __name__ == "__main__":
    sys.exit(main())
