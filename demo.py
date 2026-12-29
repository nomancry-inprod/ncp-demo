"""One local, disposable gateway + database round trip."""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from http.client import HTTPResponse
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
HOST = "127.0.0.1"


def request(port, method, path, token=None, body="", expected=200):
    # Both servers parse a single receive. Send the small request in one write.
    auth = f"Authorization: Bearer {token}\r\n" if token else ""
    data = body.encode("ascii")
    header = (f"{method} {path} HTTP/1.1\r\nHost: {HOST}:{port}\r\n{auth}"
              f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n")
    with socket.create_connection((HOST, port), timeout=5) as connection:
        connection.sendall(header.encode("ascii") + data)
        with HTTPResponse(connection) as response:
            response.begin()
            data = json.loads(response.read())
            if response.status != expected or data.get("ok") != (expected == 200):
                raise RuntimeError(f"{method} {path}: HTTP {response.status}, {data}")
            return data


def start(stack, root, name, engine, token):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    binary = BIN / (name + (".exe" if os.name == "nt" else ""))
    directory = root / name
    directory.mkdir()
    process = stack.enter_context(subprocess.Popen(
        [binary, "serve", "--dir", directory, "--port", str(port),
         "--auth-token", token], cwd=root))
    stack.callback(process.kill)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited with {process.returncode}")
        try:
            if request(port, "GET", "/health").get("engine") == engine:
                return port
        except ConnectionRefusedError:
            time.sleep(0.1)
    raise RuntimeError(f"{name} did not become ready")


def main():
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        db_key = secrets.token_hex(16)
        gateway_key = secrets.token_hex(16)
        db = start(stack, Path(tmp), "strata", "strata", db_key)
        gateway = start(stack, Path(tmp), "aegis", "aegis", gateway_key)
        address = f"{HOST}:{db}"
        path = "/kv/greeting"
        request(gateway, "POST", "/admin/cmd", gateway_key,
                f"ROUTE ADD /kv/ {address} 30")
        request(gateway, "GET", path, expected=401)
        print("PASS  Gateway denied anonymous access (401)")
        for method, value in [("PUT", "Sawasdee_nc"), ("GET", "")]:
            route = request(gateway, method, path, gateway_key)
            if route.get("upstream") != address:
                raise RuntimeError("Unexpected destination")
            result = request(db, method, path, db_key, value)
            if result.get("key") != "greeting":
                raise RuntimeError(f"Unexpected key: {result}")
        if result.get("value") != "Sawasdee_nc":
            raise RuntimeError(f"Read-back failed: {result}")
        print("PASS  PUT + GET /kv/greeting = Sawasdee_nc")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"Demo failed: {error}")
