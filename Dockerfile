FROM rust:1.85-bookworm AS nc-builder
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN cargo install --locked --git https://github.com/nomancry-inprod/nomancry --tag v0.0.41 --bin nc nc

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev git python3 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=nc-builder /usr/local/cargo/bin/nc /usr/local/bin/nc

WORKDIR /app
COPY . .
EXPOSE 7432 7433 7434 7435 7436 7437 7438
CMD ["python3", "showcase.py", "--no-browser", "--no-policy", "--keep"]
