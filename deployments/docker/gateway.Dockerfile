FROM golang:1.23-alpine AS build
WORKDIR /src
COPY services/gateway ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /out/ipx-gateway .

FROM alpine:3.20
RUN addgroup -S ipx && adduser -S -G ipx -u 10001 ipx
COPY --from=build /out/ipx-gateway /ipx-gateway
USER ipx
EXPOSE 8080
ENTRYPOINT ["/ipx-gateway"]
