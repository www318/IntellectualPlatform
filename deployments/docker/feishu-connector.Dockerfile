FROM golang:1.23-alpine AS builder
WORKDIR /src
COPY services/feishu-connector/go.mod ./go.mod
RUN go mod download
COPY services/feishu-connector/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/feishu-connector .

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=builder /out/feishu-connector /feishu-connector
USER nonroot:nonroot
EXPOSE 8085
ENTRYPOINT ["/feishu-connector"]
