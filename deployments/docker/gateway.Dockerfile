FROM golang:1.23-alpine AS build
WORKDIR /src
COPY services/gateway ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /out/ipx-gateway .

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/ipx-gateway /ipx-gateway
EXPOSE 8080
ENTRYPOINT ["/ipx-gateway"]
