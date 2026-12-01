#!/usr/bin/env bash
# 将本地已构建的镜像部署到独立主机；目标目录的 .env 由运维预先配置。
# 必填：BRIDGE_VERSION、DEPLOY_HOST、DEPLOY_USER、SSH_KEY_FILE、SSH_KNOWN_HOSTS_FILE。
set -euo pipefail
cd "$(dirname "$0")/.."

: "${BRIDGE_VERSION:?请指定已构建镜像的版本}"
: "${DEPLOY_HOST:?请指定目标主机}"
: "${DEPLOY_USER:?请指定 SSH 用户}"
: "${SSH_KEY_FILE:?请指定 SSH 私钥文件}"
: "${SSH_KNOWN_HOSTS_FILE:?请指定已核验的 known_hosts 文件}"
[[ "$BRIDGE_VERSION" =~ ^[0-9A-Za-z_][0-9A-Za-z._-]{0,127}$ ]] || { echo 'invalid BRIDGE_VERSION' >&2; exit 1; }
[[ "$DEPLOY_HOST" =~ ^[0-9A-Za-z][0-9A-Za-z.-]*$ ]] || { echo 'invalid DEPLOY_HOST' >&2; exit 1; }
[[ "$DEPLOY_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo 'invalid DEPLOY_USER' >&2; exit 1; }
test -s "$SSH_KEY_FILE"
test -s "$SSH_KNOWN_HOSTS_FILE"

image="langfuse-otlp-bridge:${BRIDGE_VERSION}"
bundle=$(mktemp -d)
trap 'rm -rf "$bundle"' EXIT
chmod 700 "$bundle"
cp -- "$SSH_KEY_FILE" "$bundle/key"
chmod 600 "$bundle/key"
ssh_options=(-i "$bundle/key" -o IdentitiesOnly=yes -o BatchMode=yes
             -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$SSH_KNOWN_HOSTS_FILE"
             -o ConnectTimeout=10)
target="${DEPLOY_USER}@${DEPLOY_HOST}"
incoming="/tmp/langfuse-otlp-bridge-${BRIDGE_VERSION}"

# 只打包运行所需的 Compose；真实 .env 和 SSH 凭据均不进入部署包。
tar -czf "$bundle/compose.tar.gz" deploy/docker-compose.yml
docker save "$image" | gzip -1 > "$bundle/image.tar.gz"
ssh "${ssh_options[@]}" "$target" "umask 077; mkdir -p '$incoming'; chmod 700 '$incoming'"
scp "${ssh_options[@]}" "$bundle/compose.tar.gz" "$bundle/image.tar.gz" "$target:$incoming/"
ssh "${ssh_options[@]}" "$target" "sudo -n bash -s -- '$BRIDGE_VERSION' '$incoming'" <<'REMOTE'
set -euo pipefail
version=$1
incoming=$2
trap 'rm -f "$incoming/compose.tar.gz" "$incoming/image.tar.gz"; rmdir "$incoming"' EXIT
directory=/opt/langfuse-otlp-bridge
image="langfuse-otlp-bridge:$version"
if [ ! -s "$directory/.env" ]; then
    echo "请先在 $directory/.env 配置目标环境的 Langfuse 地址和项目凭据。" >&2
    exit 1
fi
chmod 600 "$directory/.env"
gzip -dc "$incoming/image.tar.gz" | docker load
docker run --rm --network none --env-file "$directory/.env" \
    "$image" validate --config=/etc/otelcol-contrib/config.yaml
tar --no-same-owner -xzf "$incoming/compose.tar.gz" -C "$directory"
cd "$directory"
if grep -q '^BRIDGE_VERSION=' .env; then
    sed -i "s/^BRIDGE_VERSION=.*/BRIDGE_VERSION=$version/" .env
else
    printf '\nBRIDGE_VERSION=%s\n' "$version" >> .env
fi
export BRIDGE_VERSION="$version" REGISTRY=
docker compose -f deploy/docker-compose.yml config --quiet
docker compose -f deploy/docker-compose.yml up -d --no-build --pull never langfuse-otlp-bridge
container=$(docker compose -f deploy/docker-compose.yml ps -q langfuse-otlp-bridge)
test "$(docker inspect --format '{{.Config.Image}}' "$container")" = "$image"
curl --fail --silent --show-error --max-time 3 --retry 10 --retry-delay 1 \
    --retry-all-errors --retry-max-time 30 http://127.0.0.1:13133/ > /dev/null
docker compose -f deploy/docker-compose.yml ps
printf 'Bridge deployed: %s\n' "$image"
REMOTE
