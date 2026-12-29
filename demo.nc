mod demo

// Small loopback requests: the services read headers and body in one receive.
fn request(port: i64, method: str, path: str, token: str, body: str, status: i64) -> str
    uses [Net.Listen]
{
    let auth = if str_eq(token, "") { "" } else {
        str_join(["Authorization: Bearer ", token, "\r\n"], "")
    }
    let wire = str_join([method, " ", path, " HTTP/1.1\r\nHost: 127.0.0.1:",
        i64_to_str(port), "\r\n", auth, "Content-Length: ", i64_to_str(str_len(body)),
        "\r\nConnection: close\r\n\r\n", body], "")
    let fd = tcp_connect_timeout("127.0.0.1", port, 2000)
    if fd < 0 { return "" }
    let sent = tcp_write_all_timeout(fd, wire, 5000).unwrap_or(-1)
    let mut raw = ""
    let mut complete = false
    while sent == str_len(wire) && str_len(raw) < 65536 {
        match tcp_read_timeout(fd, 8192, 5000) {
            Err(_) => { break },
            Ok(chunk) => {
                let part = trust(chunk)
                if str_len(part) == 0 { break }
                raw = str_concat(raw, part)
                let pieces = str_split(raw, "\r\n\r\n")
                if pieces.len() == 2 {
                    let length = str_split(pieces[0], "Content-Length: ")
                    if length.len() == 2 && str_eq(i64_to_str(str_len(pieces[1])), str_split(length[1], "\r\n")[0]) {
                        complete = true
                        break
                    }
                }
            },
        }
    }
    tcp_close(fd)
    if !complete { return "" }
    let parts = str_split(raw, "\r\n\r\n")
    if parts.len() != 2 { return "" }
    let prefix = str_join(["HTTP/1.1 ", i64_to_str(status), " "], "")
    if !str_starts_with(parts[0], prefix) { return "" }
    if str_contains(parts[0], "application/octet-stream") { return parts[1] }
    if json_get_bool(parts[1], "ok").unwrap_or(status != 200) != (status == 200) { return "" }
    return parts[1]
}

fn ready(port: i64, engine: str) -> bool uses [Net.Listen, Clock] {
    let mut attempt = 0
    while attempt < 100 {
        let health = request(port, "GET", "/health", "", "", 200)
        if str_eq(json_get_str(health, "engine").unwrap_or(""), engine) { return true }
        sleep_ms(100)
        attempt = attempt + 1
    }
    return false
}

struct Service {
    name: str,
    port: i64,
    token: str,
    pid: i64,
}

fn call(s: Service, method: str, path: str, body: str) -> str uses [Net.Listen] {
    return request(s.port, method, path, s.token, body, 200)
}

// Keep the lease open for the DB checks, then revoke it even on a failed read.
fn leased_greeting(vault: Service, db: Service, gw: Service) -> str uses [Net.Listen, IO] {
    let put = call(vault, "PUT", "/v1/secrets/dbtoken", db.token)
    if !str_eq(json_get_str(put, "secret").unwrap_or(""), "dbtoken") {
        print("FAIL  Vault secret write")
        return ""
    }
    let lease = call(vault, "POST", "/v1/leases/dbtoken", "")
    let id = json_get_str(lease, "lease_id").unwrap_or("")
    let key = json_get_str(lease, "value").unwrap_or("")
    if str_len(id) == 0 { print("FAIL  Vault lease ID") return "" }
    let mut value = ""
    if str_eq(key, db.token) {
        value = greeting(db, gw, key)
    } else { print("FAIL  Leased token mismatch") }
    let revoke = call(vault, "POST", str_concat("/v1/leases/revoke/", id), "")
    if !json_get_bool(revoke, "revoked").unwrap_or(false) {
        print("FAIL  Vault lease revocation")
        return ""
    }
    print("PASS  Vault issued and revoked a lease")
    return value
}

fn greeting(db: Service, gw: Service, key: str) -> str uses [IO, Net.Listen] {
    let upstream = str_concat("127.0.0.1:", i64_to_str(db.port))
    let route = str_join(["ROUTE ADD /kv/ ", upstream, " 30"], "")
    if str_eq(call(gw, "POST", "/admin/cmd", route), "") { return "" }
    let path = "/kv/greeting"
    if str_eq(request(gw.port, "GET", path, "", "", 401), "") { return "" }
    print("PASS  Gateway denied anonymous access (401)")
    let mut greeting_value = ""
    for method in ["PUT", "GET"] {
        let decision = call(gw, method, path, "")
        if !str_eq(json_get_str(decision, "upstream").unwrap_or(""), upstream) { return "" }
        let value = if str_eq(method, "PUT") { "Sawasdee_nc" } else { "" }
        let result = request(db.port, method, path, key, value, 200)
        if !str_eq(json_get_str(result, "key").unwrap_or(""), "greeting") { return "" }
        if str_eq(method, "GET") { greeting_value = json_get_str(result, "value").unwrap_or("") }
    }
    return greeting_value
}

fn round_trip(storage: Service, broker: Service, metrics: Service, value: str) -> i64 uses [Net.Listen, IO] {
    let path = "/buckets/demo/greeting"
    let receipt = call(storage, "PUT", path, value)
    if !json_get_bool(receipt, "stored").unwrap_or(false) {
        print("FAIL  Storage PUT")
        return 1
    }
    let publish = call(broker, "POST", "/cmd", str_concat("PUBLISH greetings ", path))
    if !str_eq(json_get_str(publish, "stream").unwrap_or(""), "greetings") {
        print("FAIL  Broker publish")
        return 1
    }
    let events = call(broker, "POST", "/cmd", "SUBSCRIBE greetings GROUP demo LIMIT 1")
    let batch = json_get(events, "events").unwrap_or("[]")
    if json_array_len(batch).unwrap_or(0) != 1 { print("FAIL  Expected one broker event") return 1 }
    let event = json_array_at(batch, 0).unwrap_or("{}")
    let received = json_get_str(event, "payload").unwrap_or("")
    if !str_eq(received, path) {
        print("FAIL  Broker event mismatch")
        return 1
    }
    print("PASS  Broker delivered /buckets/demo/greeting")
    // Only use a verified path with the local storage credentials.
    if !str_eq(call(storage, "GET", received, ""), value) {
        print("FAIL  Storage read-back mismatch")
        return 1
    }
    print("PASS  Storage returned Sawasdee_nc")
    let write = call(metrics, "POST", "/cmd", "METRIC SET demo_delivered 1")
    let read = call(metrics, "POST", "/cmd", "METRIC GET demo_delivered")
    if !str_eq(json_get_str(write, "metric").unwrap_or(""), "demo_delivered")
        || !str_eq(json_get_str(read, "metric").unwrap_or(""), "demo_delivered")
        || json_get_i64(read, "value").unwrap_or(-1) != 1 {
        print("FAIL  Metrics read-back mismatch")
        return 1
    }
    print("PASS  Metrics demo_delivered = 1")
    return 0
}

fn demo(db: Service, gw: Service, vault: Service, storage: Service, broker: Service, metrics: Service) -> i64
    uses [IO, Net.Listen]
{
    let value = leased_greeting(vault, db, gw)
    if !str_eq(value, "Sawasdee_nc") { print("FAIL  Greeting flow") return 1 }
    print("PASS  PUT + GET /kv/greeting = Sawasdee_nc")
    return round_trip(storage, broker, metrics, value)
}

fn run_step(cmd: str) -> bool uses [Proc, IO] {
    if proc_status(cmd).unwrap_or(-1) != 0 {
        print(str_concat("Command failed: ", cmd))
        return false
    }
    return true
}

fn build_service(repo: str, revision: str, output: str) -> bool uses [Proc, IO, FS.Read, FS.Write] {
    if fs_exists(output) { return true }
    print(str_concat("Building ", repo))
    let src = str_concat("bin/", revision)
    let git = str_join(["git -C ", src, " "], "")
    if !run_step(str_concat("git init --quiet ", src)) { return false }
    if !run_step(str_join([git, "fetch --quiet --depth=1 https://github.com/nomancry-inprod/",
            repo, ".git ", revision], "")) { return false }
    if !run_step(str_concat(git, str_concat("checkout --quiet --detach ", revision))) { return false }
    let pending = str_join([src, "/", if str_ends_with(output, ".exe") { "service.exe" } else { "service" }], "")
    if !run_step(str_join(["cd ", src, " && nc build --release src/main.nc -o ../../", pending], "")) {
        return false
    }
    return !fs_rename(pending, output).is_err()
}

fn build(win: bool) -> bool uses [Proc, IO, FS.Read, FS.Write] {
    if !fs_exists("bin") && fs_mkdir("bin").is_err() { return false }
    let ext = if win { ".exe" } else { "" }
    return build_service("ncp-db", "6d8d96eac58ca6d5c065d9d1720f6aedffe0b5d1", str_concat("bin/strata", ext))
        && build_service("ncp-gateway", "5683257d3c2adfd3b4f1051c4b0638bf54e864e5", str_concat("bin/aegis", ext))
        && build_service("ncp-broker", "398af33fd30588ca4d70c6b40c9e3156fe434d1d", str_concat("bin/conduit", ext))
        && build_service("ncp-storage", "380962e541f1d8abaf3b3cf9a5b2d00304a83bdb", str_concat("bin/stash", ext))
        && build_service("ncp-vault", "291451d8d5c55f14b6942ca81a7c4228721f0e90", str_concat("bin/veil", ext))
        && build_service("ncp-metrics", "38b5944f07ef4f02df7fbf76ce8f7c59843ff333", str_concat("bin/pulse", ext))
}

fn free_port() -> i64 uses [Net.Listen] {
    let fd = tcp_listen_addr("127.0.0.1", 0)
    if fd < 0 { return -1 }
    let port = tcp_listen_port(fd)
    tcp_close(fd)
    return port
}

fn nonce() -> str uses [Crypto.Rng] {
    return str_join([i64_to_str(u64_to_i64(csprng_u64())), "x",
                     i64_to_str(u64_to_i64(csprng_u64()))], "")
}

// Only constant executable names, generated decimal ports and nonce strings
// enter these commands. No HTTP response is ever used as a command.
fn start(win: bool, name: str, folder: str, port: i64, key: str) -> i64 uses [Proc, Crypto.Rng] {
    let data = str_join([folder, "/", name], "")
    let extra = if str_eq(name, "veil") || str_eq(name, "stash") { str_concat(" --master-pass ", nonce()) } else { "" }
    let args = str_join(["serve --dir ", data, " --port ", i64_to_str(port), " --auth-token ", key, extra], "")
    let mut command = str_join(["./bin/", name, " ", args, " >", data, ".log 2>&1 </dev/null & echo $!"], "")
    if win {
        command = str_join(["powershell.exe -NoProfile -NonInteractive -Command \"(Start-Process -WindowStyle Hidden -PassThru -FilePath ./bin/",
            name, ".exe -ArgumentList '", args, "').Id\""], "")
    }
    let pid = str_trim(proc_run(command).unwrap_or(""))
    return json_parse_i64(pid).unwrap_or(-1)
}

fn stop(win: bool, pid: i64) -> bool uses [Proc] {
    if pid <= 1 { return false }
    let id = i64_to_str(pid)
    if win {
        return proc_status(str_concat("taskkill /F /PID ", id)).unwrap_or(-1) == 0
    }
    return proc_status(str_concat("kill -TERM ", id)).unwrap_or(-1) == 0
}

fn remove_dir(win: bool, path: str) -> bool uses [Proc, FS.Write, FS.Read, IO] {
    // NC's fs_exists opens a file, which fails for directories on Windows.
    if win {
        return run_step(str_join(["powershell.exe -NoProfile -NonInteractive -Command \"if ([IO.Directory]::Exists('",
            path, "')) { [IO.Directory]::Delete('", path, "') }\""], ""))
    }
    return !fs_exists(path) || !fs_remove(path).is_err()
}

fn shutdown(win: bool, dir: str, services: vec[Service]) -> bool uses [Proc, IO, FS.Write, FS.Read, Clock] {
    // Stop all children even if one failed its readiness check.
    let mut clean = true
    for s in services {
        if !stop(win, s.pid) {
            print(str_concat("FAIL  Could not stop ", s.name))
            clean = false
        }
    }
    if !clean { return false }
    sleep_ms(100)
    for s in services {
        let path = str_join([dir, "/", s.name], "")
        let wal = str_join([path, "/wal.", s.name], "")
        if fs_exists(wal) && fs_remove(wal).is_err() { clean = false }
        if !win { let _log = fs_remove(str_concat(path, ".log")) }
        if !remove_dir(win, path) { clean = false }
    }
    return clean && remove_dir(win, dir)
}

pub fn main() -> i64 uses [IO, Env, Net.Listen, Clock, Crypto.Rng, Proc, FS.Write, FS.Read] {
    let win = str_eq(env_get("OS").unwrap_or(""), "Windows_NT")
    if !build(win) { print("Build failed: check Git and nc on PATH") return 1 }
    let dir = str_concat("bin/run-", nonce())
    if fs_mkdir(dir).is_err() { print("Cannot create run directory") return 1 }
    let mut services: vec[Service] = []
    for name in ["strata", "aegis", "veil", "stash", "conduit", "pulse"] {
        // The previous service already bound its socket before we pick the next.
        let port = free_port()
        if port < 1024 { print("FAIL  No free port") break }
        let key = nonce()
        let pid = start(win, name, dir, port, key)
        if pid <= 1 { print(str_concat("FAIL  Cannot start ", name)) break }
        services.push(Service { name: name, port: port, token: key, pid: pid })
        if !ready(port, name) { print(str_concat("FAIL  Health check: ", name)) break }
    }
    let mut code = 1
    if services.len() == 6 {
        print("PASS  All six services ready")
        code = demo(services[0], services[1], services[2], services[3], services[4], services[5])
    }
    if !shutdown(win, dir, services) { print(str_concat("Check run directory: ", dir)) return 1 }
    return code
}
