FROM golang:1.27-bookworm AS builder

WORKDIR /app
ENV GOPROXY=https://goproxy.cn,https://goproxy.io,https://proxy.golang.org,direct
ENV GOSUMDB=off
ENV GOPRIVATE=github.com/sarrazola/*
COPY go.mod go.sum ./
RUN for i in 1 2 3; do go mod download && break || sleep 5; done
COPY . .
RUN go vet ./... && go test ./... && CGO_ENABLED=0 go build -trimpath -o bridge .

FROM debian:bookworm-slim AS runner

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 bridge \
    && useradd --uid 10001 --gid bridge --create-home bridge \
    && mkdir -p /data \
    && chown bridge:bridge /data

ENV WHATSAPP_BRIDGE_HOST=0.0.0.0 \
    WHATSAPP_BRIDGE_PORT=3101

WORKDIR /app
COPY --from=builder --chown=bridge:bridge /app/bridge ./bridge

USER bridge

EXPOSE 3101

CMD ["/app/bridge"]
