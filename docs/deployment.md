# Langfuse Bridge 构建、部署与验收

更新日期：2026-12-02。Bridge 使用 Collector contrib 0.166.0 和新增 API，构建两个镜像、发布一个独立 Swarm Stack。目录、职责和阶段范围见 [实施方案](implementation-plan.md)，客户端数据契约见 [OTLP 接入文档](otlp-integration.md)。

## 1. 发布链路

```text
langfuse_otlp_bridge_test（从 main 读取 Jenkinsfile）
  → 构建两个镜像，校验 Collector 配置与 API 装配
  → 推送 ACR
  → Publish over SSH：Suunto-APP-Cloud-China
  → 跳板机 → Swarm Manager 172.18.0.150
  → 独立 Stack langfuse-otlp-bridge → 节点 suuntotest-ai-langfuse（172.18.0.161，workload=ai-observability）
```

本项目仅借用集群、ACR 和既有 SSH 发布基础设施；不调用 Agent 的部署脚本，仅 API 额外接入可配置的业务集群网络，不管理其他服务的数据或容器。Stack 包含 `bridge`（Collector）与 `api` 两个服务，各一个副本，共用自己的 overlay 网络，无需额外数据库或数据卷。

API 通过 Nacos 发现内网鉴权实例。当前鉴权服务位于 `suunto_net`（172.31.0.0/24）；只连项目自己的 overlay 网络无法访问这些实例，因此 API 同时连接项目网络与该集群网络，Collector 仍仅连接项目网络。不依赖 Agent、Memory 或 MCP 的服务与配置，也不修改集群网络。

API 的容器端口为 8443（HTTP），发布宿主机端口默认也是 8443。公网 HTTPS 由现有业务网关承担。API 在真实鉴权函数已装配、Collector 健康时注册 `langfuse-otlp-bridge → 172.18.0.161:8443`；未就绪或退出时注销。`/healthz` 为进程存活，`/readyz` 为 API 就绪，部署脚本检查后者。就绪检查不使用真实用户凭证，不保证每次业务云鉴权成功；实际请求仍逐次发现与鉴权，失败则拒收。

## 2. Jenkins Job 和配置

作业：`suunto-ai-cn-test/langfuse_otlp_bridge_test`，使用 Pipeline from SCM：

- 仓库：`https://github.com/moshinian/langfuse-otlp-bridge.git`。
- Branch Specifier：`*/main`。
- Script Path：`Jenkinsfile`。
- 开发在 `develop`，通过 PR 合并到 `main` 后供 Job 使用。

构建参数只有 `RELEASE_ACTION`：

| 选项 | 行为 |
| --- | --- |
| `BUILD`（默认） | 构建、校验并推送两个镜像，不发布服务 |
| `DEPLOY` | 构建并推送两个镜像，发布独立 Swarm Stack，再确认 Collector 存活及 API 就绪 |

复用已有凭据和基础设施：

| 名称 | 用途 |
| --- | --- |
| `Aliyun-ACR` | Jenkins Username/password，登录已有 ACR |
| `Suunto-APP-Cloud-China` | Publish over SSH 的既有跳板机连接配置 |
| `suunto-agent-1030-worker-ssh` | 已有 Secret file，用于登录 161 探测任务健康，沿用既有 SSH 私钥 |

本项目的 `langfuse-otlp-bridge-test-env` 为 Secret file，当前两项运行配置仅注入 Collector，不传给 API：

```dotenv
LANGFUSE_TRACES_ENDPOINT=http://172.18.0.161:3000/api/public/otel/v1/traces
LANGFUSE_AUTHORIZATION=Basic <项目PublicKey:SecretKey的Base64编码>
```

凭据在 `suunto-ai-cn-test` 文件夹可见的存储中维护。Basic 值由目标 Langfuse 项目的 Public Key 与 Secret Key 拼成 `PublicKey:SecretKey` 后编码；网页登录密码不能用于 OTLP。Swarm 的 `env_file` 会保留外层引号，鉴权值须按上例直接填写，不加引号；文件由 Docker 读取，不用 shell `source`。发布前须将此 Secret file 更新为 161 上目标项目的密钥，不能沿用旧实例凭据；此处使用内网地址，不使用本地 SSH 隧道的 localhost 地址。

实际密钥不进 Git、镜像、日志或构建归档。Jenkins 临时发布目录、跳板机和 Manager 上的运行配置 / registry 凭据在流程结束时清理；Worker 私钥仅交给跳板机，不发送给 Manager。运行环境由 Swarm 服务配置保存。

## 3. 发布实现

- [Jenkinsfile](../Jenkinsfile)：检出源码，生成“提交前 12 位 + 构建号”版本，构建并推送，交给现有 SSH 插件。
- [build.sh](../deploy/build.sh)：构建两个同版本镜像，使用合成环境变量和 `--network none` 执行 Collector `validate` 和 API 应用工厂装配检查；设置 `REGISTRY` 时推送两个镜像。
- [stack.yml](../deploy/stack.yml)：两个单副本服务、`node.labels.workload == ai-observability` 标签约束和独立 overlay 网络；Collector 限制 1 CPU / 768 MiB，API 限制 0.5 CPU / 256 MiB。API 接入集群网络并发布宿主机端口，不接收 Collector 的密钥文件。
- [deploy.sh](../deploy/deploy.sh)：跳板机将小型发布包交给 Manager，由 Manager 登录 VPC registry 并执行原生 `docker stack deploy --with-registry-auth --detach=false`。部署最长等待 180 秒，再分别在任务网络内探测 Collector `13133` 和 API `8443/readyz`。

公网 push 与 VPC pull 沿用现有 ACR。主机、节点、registry 和本项目控制目录集中在 Jenkinsfile 的 environment 段；后续换机器修改这些部署配置和对应 SSH 凭据即可，不改 Collector 或其他业务项目。

部署检查构建 / 配置、Swarm 任务收敛及两个进程存活。API 就绪与进程存活分开，当前默认未就绪；检查成功不代表真实鉴权或 Langfuse 写入成功。第一阶段代码变更不等于 Jenkins 或云侧已经执行发布。

## 4. 本地构建与联调

本地构建不依赖 Jenkins 或真实运行凭据：

```bash
unset REGISTRY
./deploy/build.sh
```

参考 [.env.example](../.env.example) 在仓库根目录准备 `.env`。本地使用 [docker-compose.yml](../deploy/docker-compose.yml)：

```bash
chmod 600 .env
REGISTRY= docker compose --env-file .env -f deploy/docker-compose.yml up -d --no-build --pull never
curl --fail --silent --show-error http://127.0.0.1:8443/healthz
curl --silent --show-error --output /dev/null --write-out '%{http_code}\n' http://127.0.0.1:8443/readyz
```

鉴权服务未配置时最后一个命令预期输出 503。本地 Compose 使用独立项目网络，仅 API 的 8443 HTTP 端口绑定 loopback，Collector 不发布端口。其 `.env` 不参与 Jenkins 发布；Jenkins 使用上述 Secret file 提供运行配置。

现阶段只维护一套部署配置，不区分 dev / test / production。默认镜像标签为 `latest`，可用 `BRIDGE_VERSION` 指定版本；Jenkins 继续使用提交号与构建号标记发布，便于回滚。现有 Nacos 命名空间 `test`、Jenkins 凭据及主机名称中的 test 是基础设施标识，沿用实际名称。

API 可配置 `BRIDGE_COLLECTOR_ENDPOINT`、`BRIDGE_COLLECTOR_HEALTH_URL`、`BRIDGE_MAX_REQUEST_BYTES`（默认 1048576）、`BRIDGE_MAX_IN_FLIGHT`（默认 16）、`BRIDGE_REQUEST_TIMEOUT`（默认 30 秒）。本地 Compose 可调整这些保护参数及下述云鉴权配置，不向 API 注入 Langfuse 密钥。

直接运行 API：

```bash
python3 -m venv .venv
.venv/bin/pip install --only-binary=:all: -r requirements.txt
.venv/bin/uvicorn bridge_service.app:create_app --factory --app-dir src \
  --host 127.0.0.1 --port 8443 --no-access-log --ws none
```

使用 Python 3.11 或以上版本。服务直接加载 `src/bridge_service`，不执行 `pip install .` 或可编辑安装。所有依赖统一维护在 `requirements.txt`，包含运行依赖及 pytest、Ruff；本地和镜像安装同一份清单，`pyproject.toml` 只提供工具配置。

Dockerfile 使用 Python 3.12，先用 `--only-binary=:all:` 安装 `requirements.txt` 中全部依赖的 wheel，再复制源码，通过 `PYTHONPATH=/app/src` 供 Uvicorn 和构建导入检查使用。没有项目打包步骤或 setuptools 依赖；某个依赖没有兼容 wheel 时，构建会报错，不会自动回退到源码构建。Jenkins 仍调用既有构建脚本，161 运行生成的镜像，无需改 Job、网关或主机 Python 环境。

云鉴权配置为 `BRIDGE_CLOUD_AUTH_SERVICE`、`BRIDGE_CLOUD_AUTH_PATH`（默认 `/apiextension/api/agentdata/data/auth`）、`BRIDGE_CLOUD_AUTH_TIMEOUT`（每次出站请求默认 3 秒）。服务名留空时 API 未就绪并拒绝上报。云鉴权经 Nacos v1 Naming HTTP API 发现健康、启用且正权重的实例，再直接调用实例的内网 HTTP 地址；没有公网地址或公网回退。发现响应上限 64 KiB，鉴权响应上限 64 字节，仅接受 HTTP 200 和 JSON 布尔值。Nacos 自身如启用认证，需要先补充相应受控凭据；当前已验证的集群 Naming 查询无需凭据。

Nacos 配置名沿用参考项目：`NACOS_REGISTER_ENABLED`、`NACOS_ADDRESS`、`NACOS_NAMESPACE`、`NACOS_GROUP`、`NACOS_SERVICE_NAME`、`NACOS_IP`、`NACOS_PORT`。Swarm 启用注册，namespace=test、group=DEFAULT_GROUP、service_name=langfuse-otlp-bridge。注册和云鉴权使用同一组 Nacos 地址、命名空间与分组。禁止多个 worker 同时持有同一 IP/端口注册记录。本地 Compose 不启用注册，也不自动接入集群网络，内网联调需要相应网络条件。

Jenkinsfile 集中维护 `BRIDGE_CLOUD_NETWORK=suunto_net`、`BRIDGE_PUBLISHED_PORT=8443`、`BRIDGE_CLOUD_AUTH_SERVICE=cloud-application-apiextension` 及目标节点。发布时把宿主机内网 IP 作为注册地址传入 Stack；不会把临时容器 IP 写死。迁移环境时调整这些参数及 Nacos 地址、命名空间和分组。确认发布端口未占用，外部网络已存在，且网关能连接宿主机内网端口；API 向鉴权实例出站只走集群网络。

### 业务网关配置（用户维护）

在 `test / DEFAULT_GROUP / cloud-api-gateway.yml` 的 `spring.cloud.gateway.routes` 中增加：

```yaml
- id: langfuse-otlp-bridge-route
  uri: lb://langfuse-otlp-bridge
  predicates:
    - Path=/telemetry/v1/traces
    - Method=POST
  filters:
    - StripPrefix=1
  metadata:
    response-timeout: 60000
```

在 `application.auth-config` 现有路径规则列表中、兜底规则前添加：

```yaml
- path: /telemetry/v1/traces
  rule: anon
```

公网地址为 `https://test-cloud-api.suunto-operations.cn/telemetry/v1/traces`。网关负责 HTTPS 和路由，Bridge 原样获取 `STTAuthorization`，通过内网云接口完成鉴权。网关的 2 MiB 正文上限仍由 API 更小的 1 MiB 上限进一步约束。只配置路由而没有可用注册实例时，网关可能返回 503；需结合 Nacos 实例及 API 就绪状态核查。

## 5. 运行和回滚

### 从 160 迁移至 161

本项目继续使用原 Jenkins Job、Swarm Manager 和 `langfuse-otlp-bridge` Stack。两个服务仅调度到带有 `workload=ai-observability` 标签的节点；管理员需确保该标签只属于 161。标签约束限制服务的运行位置，Jenkins 自身仍在原执行节点运行。

PR 合并到 `main` 后，先更新上述 Jenkins Secret file，再执行 `RELEASE_ACTION=DEPLOY`。发布前不要手动停止 160 的 Bridge；同一 Stack 更新调度位置时，旧任务由 Swarm 替换，切换期间可能短暂中断，不承诺无损切换。

发布后逐项确认：

1. Collector 和 API 两个任务均运行在 161，Collector 健康且 API `/readyz` 返回 200。
2. Nacos 中 Bridge 的健康实例为 `172.18.0.161:8443`，旧 160 实例已注销。
3. API 经 `suunto_net` 发现并调用云鉴权服务，真实有效凭据通过、无效凭据拒绝；合成 trace 能在新 Langfuse 项目查到。
4. 161 验收成功后，检查 160 不再运行本项目 API / Collector。Swarm 的历史任务记录可以保留，不应再有运行中的旧任务；如有本项目旧 Compose 原型残留，再单独清理。其他项目服务、镜像和数据卷不属于清理范围。

`/readyz` 只验证鉴权适配器装配和 Collector 健康，不能替代真实云鉴权与数据送达验收。无法从本地登录 Manager 时，可依据 Jenkins 的发布结果和目标节点检查确认；无法确认的项目需明确记录。

在 Manager 查看本项目：

```bash
docker stack services langfuse-otlp-bridge
docker service ps langfuse-otlp-bridge_bridge
docker service logs --tail 100 langfuse-otlp-bridge_bridge
docker service logs --tail 100 langfuse-otlp-bridge_api
```

回滚使用上一已验证的镜像版本重新发布本项目 Stack。不要删除或清理其他 Stack、网络、镜像或卷。流水线不提供数据库迁移、全栈回归或自定义发布框架。

内存队列重启后不保留，队列满、重试耗尽也可能丢弃；不承诺零丢失。监控接收 / 拒收、导出失败、队列和资源使用。内容及上报凭据不得写入日志。

## 6. 端到端验收与环境记录

Stack 发布成功后，再独立完成接入文档第 8 节验收：

1. 当前 R4 要求请求级 span 和用量，先确认接入方满足第 5.2 节的用量口径。
2. 使用 [make_trace.py](examples/make_trace.py) 及实际 protobuf exporter 验证 ID、层级、字段改写、消息、工具与用量。合成样例去重后合计 84 tokens。
3. 验证目标 Langfuse 的项目密钥、OTLP 接口和实际 trace 可见性，确认 ingestion v4 支持；R7 / R8 当前保持注释。
4. 接入云侧鉴权和公网路由，验证缺失 / 无效凭据、超时、限流及防绕过行为，再开放 App 联调。
5. 使用双端真实 App / SDK 构建验收完整回合，记录版本、trace ID、HTTP / partial-success 和内容核对结果。

Langfuse 内网管理入口为 <http://172.18.0.161:3000/auth/sign-in>；本地浏览器通过 SSH 转发访问。它不是 App 的上报 URL，旧的 test-ai-telemetry 域名已停用。

2026-12-01 首次手工部署的记录：160 的 `/opt/langfuse-otlp-bridge` 中运行 Compose 原型 `langfuse-otlp-bridge:822eecc-20261201`，健康与双编码空批次返回 200，Bridge 网络访问 Nacos 返回 200；当次测试 Langfuse 健康接口返回 502。空批次不验证字段改写和实际写入，Nacos 连通不代表注册或鉴权逻辑已实现。后续以 Jenkins Swarm 发布结果为准。
