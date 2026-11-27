FROM golang:1.23-alpine AS builder
WORKDIR /src
COPY services/feishu-connector/go.mod ./go.mod
RUN go mod download
COPY services/feishu-connector/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/feishu-connector .

FROM alpine:3.20
RUN addgroup -S ipx && adduser -S -G ipx -u 10001 ipx
COPY --from=builder /out/feishu-connector /feishu-connector
COPY --from=builder /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
USER ipx
EXPOSE 8085
ENTRYPOINT ["/feishu-connector"]
