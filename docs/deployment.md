# Langfuse Bridge 构建、部署与验收

文档整理于 2026-12-11，历史验收保留原日期。Bridge 使用 Collector contrib 0.166.0 和新增 API，构建两个镜像、发布一个独立 Swarm Stack。目录、职责和阶段范围见 [实施方案](implementation-plan.md)，客户端数据契约见 [OTLP 接入文档](otlp-integration.md)。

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

API 的容器端口为 8443（HTTP），发布宿主机端口默认也是 8443。公网 HTTPS 由独立域名的反向代理承担，转发到 `http://172.18.0.161:8443`，不经过业务 Gateway。API 不向 Nacos 注册自身，只使用 SDK 查询和订阅云鉴权实例。`/healthz` 为进程存活，`/readyz` 为 API 就绪，部署脚本检查后者。就绪检查不使用真实用户凭证，不保证每次业务云鉴权成功；实际请求通过 SDK 获取可用实例后逐次鉴权，失败则拒收。启用云鉴权时，SDK 首次连接失败会导致应用启动失败；启动后 `/readyz` 不探测 Nacos 或云鉴权。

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

部署检查构建 / 配置、Swarm 任务收敛及两个进程存活。API 就绪与进程存活分开，未配置鉴权服务时未就绪；部署检查成功不代表真实鉴权或 Langfuse 写入成功，需另外完成端到端验收。当前发布与验收记录见第 6 节。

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

展示兼容由 API 完成：为标准 `parts` 消息添加 Langfuse input/output 属性，原始消息保留。原始及适配后请求体均受 `BRIDGE_MAX_REQUEST_BYTES` 限制；需要发布新 API 镜像后生效，不回填旧记录。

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

云鉴权配置为 `BRIDGE_CLOUD_AUTH_SERVICE`、`BRIDGE_CLOUD_AUTH_PATH`（默认 `/apiextension/api/agentdata/data/auth`）、`BRIDGE_CLOUD_AUTH_TIMEOUT`（每次出站请求默认 3 秒）。服务名留空时 API 未就绪并拒绝上报。云鉴权经 Nacos Python SDK 的 `list_instances(subscribe=True, healthy_only=True)` 发现健康、启用且正权重的实例，再直接调用实例的内网 HTTP 地址；没有公网地址或公网回退。实例发现使用 SDK gRPC 与订阅缓存，原 HTTP 发现响应的 64 KiB 限制不再适用；鉴权响应上限 64 字节，仅接受 HTTP 200 和 JSON 布尔值。Nacos 自身如启用认证，需要先补充相应受控凭据；当前已验证的集群 Naming 查询无需凭据。

Nacos 配置仅保留 `NACOS_ADDRESS`、`NACOS_NAMESPACE`、`NACOS_GROUP`，默认 namespace=test、group=DEFAULT_GROUP。`NACOS_REGISTER_ENABLED`、`NACOS_SERVICE_NAME`、`NACOS_IP`、`NACOS_PORT` 已移除，旧环境变量不再被读取；部署脚本也不再传递 `NACOS_ADVERTISE_IP`。本地 Compose 不自动接入集群网络，联调仍需对应私网连通性。

每个 API 进程持有一个 SDK 客户端，首次查询建立订阅，后续使用 SDK 缓存并接受服务端推送；SDK 负责断线重连和恢复订阅，不自行实现发现轮询。关闭旧磁盘缓存加载，并接受空列表覆盖缓存，避免保留已移除的实例。Nacos 暂时不可达时可能继续使用内存中的实例地址，但每次请求仍实际调用云侧鉴权；无可用实例、发现超时或鉴权异常返回 503。

保留固定版本 `nacos-sdk-python==2.0.11`。该版本的 `shutdown()` 错误地等待同步 `stop()`，且未关闭 redo 任务；`cloud_auth.py` 因此在生命周期结束时显式关闭 SDK 原生连接、更新器和 redo 任务，启动失败也执行清理。升级 SDK 时需一并复核并移除这段兼容处理。SDK 默认日志与发现缓存写入容器用户 home，不含用户上报凭据，不挂载共享持久卷。

SDK 使用客户端 gRPC 端口，默认是 `NACOS_ADDRESS` 端口加 1000：当前 `172.18.0.110:8848` 对应 `172.18.0.110:9848`。网络策略必须允许该端口及云鉴权实例的 HTTP 端口；仅能访问 Nacos HTTP 8848 不足以运行 SDK。首次连接和每次实例查询受 `BRIDGE_CLOUD_AUTH_TIMEOUT` 约束；启动连接失败由 Swarm 的既有重启策略恢复，不带着未初始化客户端接收流量。

Jenkinsfile 集中维护 `BRIDGE_CLOUD_NETWORK=suunto_net`、`BRIDGE_PUBLISHED_PORT=8443`、`BRIDGE_CLOUD_AUTH_SERVICE=cloud-application-apiextension` 及目标节点。宿主机 IP 用于部署健康检查，不作为 Nacos 注册地址。迁移环境时调整这些参数及 Nacos 地址、命名空间和分组。确认发布端口未占用，外部网络已存在，且 HTTPS 反向代理能连接宿主机内网端口；API 向鉴权实例出站只走集群网络。

### 当前公网入口（运维维护）

```text
客户端：POST https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces
  → 独立域名 HTTPS 反向代理
  → http://172.18.0.161:8443/v1/traces
  → Bridge 云鉴权 → Collector → Langfuse
```

转发保留 `/v1/traces` 路径、请求正文、Content-Type 和 STTAuthorization，不需要剥离路径前缀。TLS 在反向代理终止，8443 上游使用 HTTP。Bridge 逐请求校验凭据，Collector 不直接对公网开放。

公网 `/healthz` 已验证返回 200 和 `{"status":"ok"}`，按当前约定保持可访问；它仅表示 API 进程存活。`/` 返回 404，不提供管理页面。公网 `/readyz` 是否开放尚未验证，部署探活仍使用内网地址。

API 请求体默认上限为 1 MiB，并发上限为 16；反向代理的正文限制、超时和流量控制参数以运维实际配置为准，当前未做容量压测。

旧业务网关入口为 `https://test-cloud-api.suunto-operations.cn/aitelemetry/v1/traces`，历史路由通过 Nacos 转发并剥离 `/aitelemetry` 前缀。该入口的 Bridge 路由已于 2026-12-04 下线，对比验证中新入口仍正常、旧入口有效凭据请求返回 404；新增接入统一使用独立域名。旧文档中的 `/telemetry/v1/traces` 不是有效入口。

## 5. 运行和回滚

### 从 160 迁移至 161

本项目继续使用原 Jenkins Job、Swarm Manager 和 `langfuse-otlp-bridge` Stack。两个服务仅调度到带有 `workload=ai-observability` 标签的节点；管理员需确保该标签只属于 161。标签约束限制服务的运行位置，Jenkins 自身仍在原执行节点运行。

PR 合并到 `main` 后，先更新上述 Jenkins Secret file，再执行 `RELEASE_ACTION=DEPLOY`。发布前不要手动停止 160 的 Bridge；同一 Stack 更新调度位置时，旧任务由 Swarm 替换，切换期间可能短暂中断，不承诺无损切换。

发布后逐项确认：

1. Collector 和 API 两个任务均运行在 161，Collector 健康且 API `/readyz` 返回 200。
2. 本次无注册版本发布后，旧 Bridge 临时实例应随旧进程退出注销或过期，不应再产生新的 Bridge 注册实例；云鉴权服务自身的注册仍须保留。不要手动删除其他服务实例。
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

### 2026-12-04 发布后验收

依据当日 12:33:57（北京时间）的发布验收记录整理。此处为历史证据，本次文档整合未重新探测线上服务。

- [PR #7](https://github.com/moshinian/langfuse-otlp-bridge/pull/7) 合并到 main 后，[Jenkins #6](https://pipeline.suunto.cn/job/suunto-ai-cn-test/job/langfuse_otlp_bridge_test/6/) 发布版本 `9bd49e407ccc-6`。当时核对了 161 上两个运行镜像和 API 源码哈希。
- Bridge 不再注册自身，Nacos 中 Bridge 实例数为 0。SDK 仍查询和订阅云鉴权实例，凭据逐请求校验。
- API 就绪、Collector 健康与 Langfuse 健康检查均返回 200。缺失及无效凭据返回 401。
- 公网 JSON trace `b6734eefac2c492abe7391f89eaec951`、Protobuf trace `beecdd10d7ec4ba883abdec0205ad2f3` 均返回 200，无拒收或部分接收错误。每条查到 5 个 observation，合计 84 tokens，输入输出已核对。

以上覆盖合成数据的公网服务端链路。真实 App / SDK、子节点先入库而父节点晚到、容量和故障场景仍需专项验收。


### 2026-12-04 代码优化与发布前验证

已移除 Bridge 自身注册，改用 SDK 查询和订阅云鉴权实例。100 项本地测试、Ruff、脚本语法和差异检查通过。发布前在 161 的临时隔离容器中加载本次源码，验证真实 Nacos gRPC 连接、健康实例查询、云侧无效凭据拒收、`/readyz` 200、缺失 / 无效凭据 401 和 SDK 任务清理；未发送 trace，临时容器已删除，正式容器与配置未变。镜像构建由既有 Jenkins DEPLOY 流程执行；构建和部署后验收须以对应构建记录为准。

### 2026-12-02 已完成的发布与服务端验收

- [Jenkins #4](https://pipeline.suunto.cn/job/suunto-ai-cn-test/job/langfuse_otlp_bridge_test/4/) 的 DEPLOY 成功，发布提交 `d4601829a727e2fba6bda4fd0cb7256fa44feaa2`，API / Collector 镜像版本均为 `d4601829a727-4`。
- 两个服务均运行在 161，并配置 `node.labels.workload == ai-observability`；API 内网 `/healthz`、`/readyz` 和 Collector 健康检查均返回 200。
- Nacos 仅保留健康实例 `172.18.0.161:8443`，160 上本项目旧容器已停止，未改动其他项目服务。
- 新公网域名的 HTTPS、缺失 / 无效凭据返回 401、有效凭据合成 JSON 上报返回 200 均已验证，OTLP 响应为 `{"partialSuccess":{}}`。
- trace `0a848a93d9a644b7bf801f8e2cb84abe` 已在 Langfuse 查询确认：5 个 observation（CHAIN、AGENT、TOOL、2 个 GENERATION），合计 84 tokens。

以上为当日服务端链路验收记录，不替代真实设备、protobuf 经新域名、故障场景和容量验收。完整验收使用[上游接入规范的联调与验收要求](otlp-integration.md#7-联调与验收)，服务端另外核对以下事项。

1. 当前 R4 要求请求级 span 和用量，先确认接入方满足[接入规范](otlp-integration.md)的请求级用量约定。
2. 使用 [make_trace.py](examples/make_trace.py) 及实际 protobuf exporter 验证 ID、层级、字段改写、消息、工具与用量。合成样例去重后合计 84 tokens。
3. 验证目标 Langfuse 的项目密钥、OTLP 接口和实际 trace 可见性，确认 ingestion v4 支持；R7 保持注释；输入输出展示兼容由 API 处理，详见[展示兼容说明](implementation-plan.md#5-langfuse-列表展示兼容)。
4. 云鉴权和公网 JSON 链路已验证，可开展 App 联调；继续验证超时、过载及防绕过行为。
5. 使用双端真实 App / SDK 构建验收完整回合，记录版本、trace ID、HTTP / partial-success 和内容核对结果。

Langfuse 内网管理入口为 <http://172.18.0.161:3000/auth/sign-in>；本地浏览器通过 SSH 转发访问。它不是 App 的上报 URL，旧的 test-ai-telemetry 域名已停用。

2026-12-01 首次手工部署的记录：160 的 `/opt/langfuse-otlp-bridge` 中运行 Compose 原型 `langfuse-otlp-bridge:822eecc-20261201`，健康与双编码空批次返回 200，Bridge 网络访问 Nacos 返回 200；当次测试 Langfuse 健康接口返回 502。空批次不验证字段改写和实际写入，Nacos 连通不代表注册或鉴权逻辑已实现。后续以 Jenkins Swarm 发布结果为准。

### 2026-12-02 展示适配发布前验证

本地新展示转换函数 → 临时 Collector → 现有 Langfuse 3.150.0 的实际写入验证通过：

| 编码 | trace ID | compact Input / Output |
| --- | --- | --- |
| JSON | `a4a64e4ab1fa4f7d99f1af92db4e45ec` | `请将 hello 转成大写。` / `HELLO` |
| protobuf | `53ab3e794e7d427b9aa6c37a15222e2c` | `请将 hello 转成大写。` / `HELLO` |

两条均包含 5 个 observation、84 tokens，原始 parts 与工具结构保留。86 项本地测试、Ruff、API / Collector 镜像构建和无网络配置 / 装配检查通过。此次验证未替换线上 Bridge，也未经过公网入口或真实云鉴权；新版本上线后仍需验证完整公网链路。临时 Collector 与 SSH 隧道已清理。
