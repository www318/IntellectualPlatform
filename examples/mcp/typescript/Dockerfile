# IPX MCP reference server — TypeScript
# Node 22.6+ strips the type annotations natively, so no build step is needed.
FROM node:22-alpine
WORKDIR /app
COPY server.ts ./
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer
EXPOSE 8201
CMD ["node", "server.ts"]
