# IPX MCP reference server — Rust
FROM rust:1-slim AS build
WORKDIR /src
COPY Cargo.toml ./
COPY src ./src
RUN cargo build --release --quiet

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/target/release/ipx-mcp-reference-rust /server
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer
EXPOSE 8201
ENTRYPOINT ["/server"]
