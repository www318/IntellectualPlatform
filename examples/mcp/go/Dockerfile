# IPX MCP reference server — Go
FROM golang:1.23-alpine AS build
WORKDIR /src
COPY go.mod ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/server .

FROM alpine:3.20
COPY --from=build /out/server /server
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer
EXPOSE 8201
ENTRYPOINT ["/server"]
