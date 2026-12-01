FROM golang:1.23-alpine AS build
# 模块代理可覆盖：默认走官方代理，受限网络下通过 build args 换成可达的镜像。
ARG GOPROXY=https://proxy.golang.org,direct
ENV GOPROXY=${GOPROXY}
WORKDIR /src
COPY services/gateway ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /out/ipx-gateway .

FROM alpine:3.20
RUN addgroup -S ipx && adduser -S -G ipx -u 10001 ipx
COPY --from=build /out/ipx-gateway /ipx-gateway
USER ipx
EXPOSE 8080
ENTRYPOINT ["/ipx-gateway"]
