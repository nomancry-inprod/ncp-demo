mod demo

// Small loopback requests: both services read headers and body in one receive.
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

fn demo(db: i64, gw: i64, db_key: str, gw_key: str) -> i64 uses [IO, Net.Listen, Clock] {
    if !ready(db, "strata") || !ready(gw, "aegis") {
        print("FAIL  Check service startup and ports")
        return 1
    }
    let upstream = str_concat("127.0.0.1:", i64_to_str(db))
    let route = str_join(["ROUTE ADD /kv/ ", upstream, " 30"], "")
    if str_eq(request(gw, "POST", "/admin/cmd", gw_key, route, 200), "") {
        print("FAIL  Route registration")
        return 1
    }
    let path = "/kv/greeting"
    if str_eq(request(gw, "GET", path, "", "", 401), "") {
        print("FAIL  Expected anonymous HTTP 401")
        return 1
    }
    print("PASS  Gateway denied anonymous access (401)")
    for method in ["PUT", "GET"] {
        let decision = request(gw, method, path, gw_key, "", 200)
        if !str_eq(json_get_str(decision, "upstream").unwrap_or(""), upstream) {
            print(str_concat("FAIL  Unexpected route for ", method))
            return 1
        }
        let value = if str_eq(method, "PUT") { "Sawasdee_nc" } else { "" }
        let result = request(db, method, path, db_key, value, 200)
        if !str_eq(json_get_str(result, "key").unwrap_or(""), "greeting") {
            print(str_concat("FAIL  DB key mismatch for ", method))
            return 1
        }
        if str_eq(method, "GET") && !str_eq(json_get_str(result, "value").unwrap_or(""), "Sawasdee_nc") {
            print("FAIL  Read-back mismatch")
            return 1
        }
    }
    print("PASS  PUT + GET /kv/greeting = Sawasdee_nc")
    return 0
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
fn start(win: bool, name: str, folder: str, port: i64, key: str) -> i64 uses [Proc] {
    let data = str_join([folder, "/", name], "")
    let args = str_join(["serve --dir ", data, " --port ", i64_to_str(port), " --auth-token ", key], "")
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

pub fn main() -> i64 uses [IO, Env, Net.Listen, Clock, Crypto.Rng, Proc, FS.Write, FS.Read] {
    let win = str_eq(env_get("OS").unwrap_or(""), "Windows_NT")
    if !build(win) { print("Build failed: check Git and nc on PATH") return 1 }
    let dir = str_concat("bin/run-", nonce())
    let db_key = nonce()
    let gw_key = nonce()
    let db = free_port()
    let mut gw = free_port()
    if gw == db { gw = free_port() }
    if db < 1024 || gw < 1024 || db == gw { print("Failed to select ports") return 1 }
    if fs_mkdir(dir).is_err() { print("Cannot create run directory") return 1 }
    let db_pid = start(win, "strata", dir, db, db_key)
    let gw_pid = start(win, "aegis", dir, gw, gw_key)
    let mut code = 1
    if db_pid > 1 && gw_pid > 1 {
        code = demo(db, gw, db_key, gw_key)
    } else { print("Could not launch services") }
    let gw_done = stop(win, gw_pid)
    let db_done = stop(win, db_pid)
    if !gw_done || !db_done { print(str_concat("Check logs in ", dir)) return 1 }
    for service in ["strata", "aegis"] {
        let path = str_join([dir, "/", service], "")
        let wal = str_join([path, "/wal.", service], "")
        if fs_exists(wal) && fs_remove(wal).is_err() { print("Cannot remove WAL") return 1 }
        if !win { let _log = fs_remove(str_concat(path, ".log")) }
    }
    for path in [str_concat(dir, "/strata"), str_concat(dir, "/aegis"), dir] {
        if win {
            if !run_step(str_concat("powershell.exe -NoProfile -NonInteractive -Command Remove-Item -LiteralPath ", path)) { return 1 }
        } else {
            if fs_remove(path).is_err() { print(str_concat("Cleanup failed: ", path)) return 1 }
        }
    }
    return code
}
