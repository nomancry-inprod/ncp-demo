#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

ROOT="$(cd .. && pwd)"
if ! command -v nc >/dev/null 2>&1; then
  if [ -x "$ROOT/nomancry/target/release/nc" ]; then
    export PATH="$ROOT/nomancry/target/release:$PATH"
  else
    echo "Building NC compiler from ../nomancry ..."
    cargo build --release --manifest-path "$ROOT/nomancry/Cargo.toml" --bin nc
    export PATH="$ROOT/nomancry/target/release:$PATH"
  fi
fi

exec python3 showcase.py "$@"
