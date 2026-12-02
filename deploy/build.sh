#!/usr/bin/env bash
# 构建 Collector 和 API 镜像，分别校验配置与应用装配。
#
# 用法：
#   ./deploy/build.sh                                  # 构建并校验默认 latest 镜像
#   BRIDGE_VERSION=0.2.0 ./deploy/build.sh               # 指定发布版本
#   REGISTRY=acr.example.com/ns BRIDGE_VERSION=0.2.0 \
#     ./deploy/build.sh                                # 校验通过后推送（先 docker login）
#
# REGISTRY 不带尾部斜杠；镜像名和版本变量与 docker-compose.yml 保持一致。
# 配置校验使用合成环境变量且禁用网络，不验证实际鉴权、字段改写或 Langfuse 送达。
set -euo pipefail
cd "$(dirname "$0")/.."

BRIDGE_VERSION="${BRIDGE_VERSION:-latest}"
[[ "$BRIDGE_VERSION" =~ ^[0-9A-Za-z_][0-9A-Za-z._-]{0,127}$ ]] || {
  echo "invalid BRIDGE_VERSION: $BRIDGE_VERSION" >&2
  exit 1
}
image="${REGISTRY:+${REGISTRY}/}langfuse-otlp-bridge:${BRIDGE_VERSION}"
api_image="${REGISTRY:+${REGISTRY}/}langfuse-otlp-bridge-api:${BRIDGE_VERSION}"

echo "→ build ${image}"
docker build -f deploy/Dockerfile.collector -t "$image" .

echo "→ validate Collector configuration"
docker run --rm --network none \
  -e LANGFUSE_TRACES_ENDPOINT=https://langfuse.invalid/api/public/otel/v1/traces \
  -e 'LANGFUSE_AUTHORIZATION=Basic dmFsaWRhdGU6dmFsaWRhdGU=' \
  "$image" validate --config=/etc/otelcol-contrib/config.yaml

echo "→ build ${api_image}"
docker build -f deploy/Dockerfile.bridge -t "$api_image" .
docker run --rm --network none "$api_image" python -c \
  'from bridge_service.app import create_app; create_app()'

if [[ -n "${REGISTRY:-}" ]]; then
  docker push "$image"
  docker push "$api_image"
  echo "→ pushed ${image} and ${api_image}"
fi

echo "done: ${image} and ${api_image}"
