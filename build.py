"""Build the pinned nc compiler and services from their public sources."""
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
SUFFIX = ".exe" if os.name == "nt" else ""


def checkout(root, name, revision):
    source = root / name
    print(f"Fetching {name} at {revision[:10]}", flush=True)
    subprocess.run(["git", "init", "--quiet", source], check=True)
    url = f"https://github.com/nomancry-inprod/{name}.git"
    subprocess.run(["git", "fetch", "--quiet", "--depth=1", url, revision],
                   cwd=source, check=True)
    subprocess.run(["git", "checkout", "--quiet", "--detach", revision],
                   cwd=source, check=True)
    return source


def main():
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        root = Path(folder)
        compiler = checkout(root, "nomancry", "6bd331eeb2215bda79fbd50a2a99e877af917967")
        target = root / "target"
        subprocess.run(["cargo", "build", "--release", "--locked", "--bin", "nc",
                        "--target-dir", target], cwd=compiler, check=True)
        nc = target / "release" / ("nc" + SUFFIX)
        services = [
            ("ncp-db", "6d8d96eac58ca6d5c065d9d1720f6aedffe0b5d1", "strata"),
            ("ncp-gateway", "5683257d3c2adfd3b4f1051c4b0638bf54e864e5", "aegis"),
        ]
        for name, revision, binary in services:
            source = checkout(root, name, revision)
            print(f"Building {binary}", flush=True)
            subprocess.run([nc, "build", "--release", "src/main.nc",
                            "-o", root / (binary + SUFFIX)], cwd=source, check=True)
        destination = ROOT / "bin"
        destination.mkdir(exist_ok=True)
        for _, _, binary in services:
            (root / (binary + SUFFIX)).replace(destination / (binary + SUFFIX))


if __name__ == "__main__":
    main()
