#!/usr/bin/env bash
# Jenkins Publish over SSH 将本项目发布包交给跳板机，再由 Manager 发布独立 Stack。
set -euo pipefail
mode=${1:?relay or manager}
cd "${2:?release directory}"
trap 'rm -f worker-key registry-user registry-password runtime.env' EXIT
read -r version manager worker node registry namespace cloud_network published_port auth_service < release
[[ "$version" =~ ^[0-9A-Za-z_][0-9A-Za-z._-]{0,127}$ ]]
for host in "$manager" "$worker" "$node" "$registry"; do
    [[ "$host" =~ ^[0-9A-Za-z][0-9A-Za-z._-]*$ ]]
done
[[ "$namespace" =~ ^[0-9A-Za-z][0-9A-Za-z_-]*$ ]]
for value in "$cloud_network" "$auth_service"; do
    [[ "$value" =~ ^[0-9A-Za-z][0-9A-Za-z._-]*$ ]]
done
[[ "$published_port" =~ ^[0-9]{1,5}$ ]] && ((published_port > 0 && published_port <= 65535))
directory="/workspace/langfuse-otlp-bridge-deploy/incoming/$version"
image="$registry/$namespace/langfuse-otlp-bridge:$version"
api_image="$registry/$namespace/langfuse-otlp-bridge-api:$version"
stack=langfuse-otlp-bridge
ssh_options=(-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new)

case "$mode" in
relay)
    key=/home/ecs-user/.ssh/SuuntoTest-Internal.pem
    chmod 600 worker-key registry-user registry-password runtime.env
    # 凭据仅保留在本次发布目录；应用节点私钥不发送到 Manager。
    ssh "${ssh_options[@]}" -i "$key" "ecs-user@$manager" \
        "umask 077; mkdir -p '$directory'; chmod 700 '$directory'"
    scp "${ssh_options[@]}" -i "$key" deploy.sh stack.yml release runtime.env registry-user registry-password \
        "ecs-user@$manager:$directory/"
    ssh "${ssh_options[@]}" -i "$key" "ecs-user@$manager" \
        "bash '$directory/deploy.sh' manager '$directory'"
    # 在任务自身网络内确认 Collector 存活和 API 就绪。
    ssh "${ssh_options[@]}" -i worker-key "ecs-user@$worker" 'sudo -n bash -s' <<'HEALTH'
set -euo pipefail
container=$(docker ps -q --filter label=com.docker.swarm.service.name=langfuse-otlp-bridge_bridge)
test -n "$container"
pid=$(docker inspect --format '{{.State.Pid}}' "$container")
nsenter -t "$pid" -n curl --fail --silent --show-error --max-time 3 \
    --retry 10 --retry-delay 1 --retry-all-errors --retry-max-time 30 http://127.0.0.1:13133/ > /dev/null
# API 就绪要求真实鉴权适配器已装配，且 Collector 健康。
api_container=$(docker ps -q --filter label=com.docker.swarm.service.name=langfuse-otlp-bridge_api)
test -n "$api_container"
api_pid=$(docker inspect --format '{{.State.Pid}}' "$api_container")
nsenter -t "$api_pid" -n curl --fail --silent --show-error --max-time 3 \
    --retry 10 --retry-delay 1 --retry-all-errors --retry-max-time 30 http://127.0.0.1:8443/readyz > /dev/null
# 一次性迁移：新 Swarm 任务健康后，仅清理本项目的旧 Compose 原型。
if [ -n "$(docker ps -aq --filter label=com.docker.compose.project=langfuse-otlp-bridge)" ]; then
    cd /opt/langfuse-otlp-bridge
    REGISTRY= docker compose -p langfuse-otlp-bridge -f deploy/docker-compose.yml down
fi
HEALTH
    printf 'Bridge deployed on %s: %s and %s (private cloud auth via Nacos)\n' "$node" "$image" "$api_image"
    ;;
manager)
    DOCKER_CONFIG=$(mktemp -d)
    export DOCKER_CONFIG
    trap 'rm -rf "$DOCKER_CONFIG"; rm -f registry-user registry-password runtime.env' EXIT
    cat registry-password | docker login "$registry" -u "$(cat registry-user)" --password-stdin
    export BRIDGE_IMAGE="$image" BRIDGE_API_IMAGE="$api_image" WORKER_NODE="$node"
    export BRIDGE_CLOUD_NETWORK="$cloud_network" BRIDGE_PUBLISHED_PORT="$published_port"
    export BRIDGE_CLOUD_AUTH_SERVICE="$auth_service" NACOS_ADVERTISE_IP="$worker"
    timeout 180 docker stack deploy --with-registry-auth --detach=false -c stack.yml "$stack"
    ;;
*)
    echo 'expected relay or manager' >&2
    exit 1
    ;;
esac
