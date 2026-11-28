# IPX MCP reference server — C
FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libjson-c-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY server.c ./
RUN cc -O2 -Wall -Wextra -o server server.c -ljson-c

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends libjson-c5 curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /src/server ./server
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer
EXPOSE 8201
ENTRYPOINT ["/app/server"]
