# Langfuse Bridge 构建、部署与验收

更新日期：2026-12-01。当前实现为 OpenTelemetry Collector contrib 0.166.0，单个镜像 `langfuse-otlp-bridge`、单个 Compose 服务 `langfuse-otlp-bridge`。客户端数据契约见 [OTLP 接入文档](otlp-integration.md)。

## 1. 部署环境与当前状态

Bridge 独立部署到阿里云 160 主机，仅借用主机资源及访问 Nacos / 业务云服务的网络条件。Compose 自行创建项目专属网络，通过配置的 HTTP(S) 地址访问 Langfuse，不依赖已有业务栈或 Langfuse 的 Docker 网络。迁移时携带本项目镜像、Compose 和目标环境的 `.env` 即可。

目标链路为 App 经公网 HTTPS 入口上报，入口调用业务云鉴权接口，验证通过后转发给 Collector。Nacos 服务发现、云侧鉴权和 HTTPS 入口尚未接线，当前先部署仅供本机访问的基础转发服务。

```text
App / SDK
    │ 公网 HTTPS，POST /v1/traces
    ▼
入口层（TLS、云侧鉴权、限流）──→ 业务云鉴权接口
    │ 验证通过，受控 HTTP :4318
    ▼
Collector Bridge ──配置的 HTTP(S) 地址──→ Langfuse
```

Langfuse 管理入口为 <https://test-ai-telemetry.suunto-operations.cn/auth/sign-in>。登录页面可访问不代表 Bridge 的 `/v1/traces` 已配置，也不代表项目密钥和 trace 写入已验证。

| 项目 | 当前实现 / 待办 |
| --- | --- |
| 构建 | `deploy/build.sh` 构建单个 Collector 镜像，并执行真实 Collector `validate` |
| 接收与适配 | OTLP/HTTP `4318`；配置支持 JSON / protobuf，启用 R1、R3–R6，R7 / R8 保持注释；目标环境仍需验证运行效果 |
| Langfuse 导出 | 完整 traces endpoint、Basic 鉴权、protobuf、ingestion v4 请求头、无压缩；需核实目标实例支持及实际送达 |
| Docker 网络 | 独立 Compose 项目 `langfuse-otlp-bridge` 自动创建专属网络，无需业务栈或 Langfuse 的外部网络 |
| App 鉴权 | 已确定复用业务云鉴权；入口代码尚未实现，完整接口地址、参数、成功判定及凭据头映射待提供 |
| HTTPS 与访问范围 | 两个端口默认仅发布到宿主机 `127.0.0.1`；`BRIDGE_BIND_ADDRESS` 可调整 `4318` 的绑定地址，开放前必须完成入口鉴权和访问限制 |
| 队列与重试 | 内存队列、有界重试、memory limiter、batch；资源、入口限额和告警需按负载配置 |
| 验收 | 配置校验与镜像构建通过不等于线上交付；双编码、字段改写、App 鉴权和实际 Langfuse 写入仍需验收 |

生产环境需要独立确认网络、项目密钥、入口和云侧鉴权配置；测试环境通过不能替代生产验收。

## 2. 部署前准备

以下命令从仓库根目录执行，需要 Docker 和 Docker Compose。发布版本统一通过 shell 环境变量 `BRIDGE_VERSION` 指定；未指定时为 `dev`，不读取版本文件。

部署机也可将 `BRIDGE_VERSION` 写入根目录 `.env`，供 Compose 在后续维护时读取；shell 中显式设置的值优先。构建脚本不读取 `.env`，构建时仍通过 shell 传入版本。

1. 在目标主机确认 Docker / Compose 可用、`4318` 与 `13133` 无冲突，并确认目标 Langfuse 地址：

   ```bash
   docker compose version
   ss -ltn
   ```

   不需要创建或加入其他项目的 Docker 网络。目标 Langfuse 的健康、API 凭据和 OTLP 写入需要分别验证。

2. 在仓库根目录准备 `.env`，仅填写运行时配置：

   ```dotenv
   LANGFUSE_TRACES_ENDPOINT=https://<langfuse-host>/api/public/otel/v1/traces
   LANGFUSE_AUTHORIZATION="Basic <项目PublicKey:SecretKey的Base64编码>"
   BRIDGE_BIND_ADDRESS=127.0.0.1
   ```

   鉴权值由目标 Langfuse 项目的 Public Key 和 Secret Key 生成，编码内容为 `PublicKey:SecretKey`，前缀为 `Basic `。原环境的密钥是否适用于新实例需另行核实。两个值均须非空；不要使用网页登录密码。容器内的 `127.0.0.1` 指向容器自身。

   ```bash
   chmod 600 .env
   docker compose -f deploy/docker-compose.yml config --quiet
   ```

   `.env` 已被 Git 和 Docker 构建上下文忽略，凭证文档也不进入构建上下文。不要输出完整 Compose 配置到公共日志，以免暴露注入的凭据。

3. 确定公网入口和云侧鉴权接线。App 上报凭据与 Bridge 出站的 Langfuse Basic 凭据分别使用；上报凭据不写入 trace 或日志。云侧接口示例使用 `STTAuthorization`，App 入站头名与该头的映射需要按正式接口约定落实。调用超时或接口不可用时拒绝放行，并按已约定的错误语义返回客户端。

4. 默认的 `4318`、`13133` 均绑定 loopback，供本机联调。若受控入口在另一台主机，通过 `BRIDGE_BIND_ADDRESS` 调整 `4318` 的绑定并限制来源；`13133` 保持仅本机访问。开放公网前验证鉴权和限流，确保外部无法绕过入口直接访问 Collector。

## 3. 构建与发布

### 本机构建

```bash
unset REGISTRY
export BRIDGE_VERSION=0.2.0
./deploy/build.sh
```

版本号为示例，发布时替换为实际版本。此命令的产物为 `langfuse-otlp-bridge:0.2.0`。脚本先构建镜像，再使用镜像内的 Collector 执行：

```text
validate --config=/etc/otelcol-contrib/config.yaml
```

校验使用合成环境变量和 `--network none`，不需要真实 `.env`，也不向 Langfuse 发请求。它只检查配置能否加载，不能替代字段改写、双编码或实际送达验收；失败时脚本退出。

### 显式发布到镜像仓库

先对实际 registry 执行 `docker login`，再运行：

```bash
REGISTRY=acr.example.com/ns BRIDGE_VERSION=0.2.0 ./deploy/build.sh
```

`REGISTRY` 为示例，替换为真实仓库命名空间且不带尾部斜杠。只有显式设置 `REGISTRY` 时脚本才在校验通过后推送，产物为 `acr.example.com/ns/langfuse-otlp-bridge:0.2.0`。Compose 使用同一套 `REGISTRY`、`BRIDGE_VERSION` 规则。

## 4. 启动与检查

本机已有构建镜像时：

```bash
unset REGISTRY
export BRIDGE_VERSION=0.2.0
docker compose -f deploy/docker-compose.yml up -d --no-build --pull never langfuse-otlp-bridge
```

从镜像仓库部署时，在目标主机准备好 `.env`，然后执行：

```bash
export REGISTRY=acr.example.com/ns
export BRIDGE_VERSION=0.2.0
docker compose -f deploy/docker-compose.yml config --quiet
docker compose -f deploy/docker-compose.yml pull langfuse-otlp-bridge
docker compose -f deploy/docker-compose.yml up -d --no-build --pull never langfuse-otlp-bridge
```

`REGISTRY` 与 `BRIDGE_VERSION` 在构建、拉取和启动阶段必须对应同一镜像。脚本不会自动启动或部署服务。Collector 配置已打包进镜像，修改配置后需要重建并发布新版本。

```bash
docker compose -f deploy/docker-compose.yml ps
docker compose -f deploy/docker-compose.yml logs --tail 100 langfuse-otlp-bridge
curl --fail --silent --show-error http://127.0.0.1:13133/
```

健康接口默认检查 `/`，只说明 Collector 的健康接口响应，不能证明 Langfuse 已接收数据。日志中避免输出内容或凭据。当前没有额外打包 HTTP 客户端或 Docker `healthcheck`，健康探测由宿主机 / 监控执行。

### Jenkins 最小流水线

根目录 [Jenkinsfile](../Jenkinsfile) 使用现有 [build.sh](../deploy/build.sh) 构建镜像，[deploy.sh](../deploy/deploy.sh) 通过 SSH 部署。使用独立作业 `langfuse_otlp_bridge_test`，配置为 Pipeline from SCM，仓库为 `https://github.com/moshinian/langgraph_otlp_bridge.git`，Branch Specifier 为 `*/main`，Script Path 为 `Jenkinsfile`。开发改动先提交 `develop`，经 PR 合并到 `main` 后供 Job 使用。

当前提交保留已验证的 SSH / Compose 发布原型。已确认的下一阶段方案为独立 Swarm Stack、单副本固定到 160，复用现有 ACR 与 Swarm Manager 发布通道；Swarm 改造及 Job 接线在本次 PR 由用户合并后继续，届时更新本节配置和凭据说明。

构建参数仅有：

| 参数 | 行为 |
| --- | --- |
| `RELEASE_ACTION=BUILD` | 默认值；构建并执行 Collector 配置校验，不访问部署机 |
| `RELEASE_ACTION=DEPLOY` | 构建后上传镜像和 Compose，启动独立 Bridge 并检查健康 |
| `DEPLOY_HOST` | Jenkins 可通过 SSH 访问的目标主机，默认 `47.116.133.254`（160 的公网地址） |

Jenkins Agent 需要 Git、Docker、Bash、SSH / SCP、tar、gzip。准备两个独立凭据：

| 凭据 ID | 类型与内容 |
| --- | --- |
| `langfuse-otlp-bridge-ssh` | SSH Username with private key；当前用户名 `ecs-user`，使用可登录 160 的私钥 |
| `langfuse-otlp-bridge-known-hosts` | Secret file；目标主机经运维核验的 OpenSSH `known_hosts` 文件，主机名须匹配 `DEPLOY_HOST` |

部署用户须能以 `sudo -n` 执行部署命令，目标机需要 Docker、Compose 和 curl。每台目标机预先创建 `/opt/langfuse-otlp-bridge/.env` 并设置权限 600；160 已具备该配置。真实 `.env` 保留在目标机，不上传到 Jenkins 或覆盖为仓库模板。

流水线使用“Git 提交前 12 位 + Jenkins 构建号”作为镜像版本。通过 SSH 传输已构建镜像，不依赖镜像仓库、现有业务 Job、Swarm Manager 或其他业务部署脚本。部署脚本在目标机再次校验配置，执行 Compose 启动，确认镜像版本及 `13133` 健康接口，并将版本写回目标 `.env`。

后续迁移只需调整目标主机、SSH 凭据和 known_hosts，并在新主机准备目标 `.env`。流水线只检查 Bridge 服务健康；Langfuse 写入、Nacos 发现、云侧鉴权和 App 真实上报仍按第 5 节验收。

同一部署脚本也可在本地调用：

```bash
export BRIDGE_VERSION=0.2.0
export DEPLOY_HOST=47.116.133.254
export DEPLOY_USER=ecs-user
export SSH_KEY_FILE=/path/to/private-key
export SSH_KNOWN_HOSTS_FILE=/path/to/known_hosts
./deploy/deploy.sh
```

调用前先构建该版本镜像。脚本不会推送 Git、创建 Jenkins 作业或触发构建；上线前先将流水线及部署配置提交到所选 SCM 分支。

## 5. 接入验收

1. **确认用量策略。** 当前 R4 删除 `turn_total` 标准用量；接入方须先提供请求级 span 与用量，见接入文档第 5.2 节。
2. **发送合成完整 trace。** 使用 [make_trace.py](examples/make_trace.py) 和接入文档第 7 节示例，验证 JSON、protobuf 含义一致，ID、层级和内容未被损坏。
3. **核对目标 Langfuse。** 按 trace ID 检查 root / agent / generation / tool 类型、用户、会话、标签、消息、工具参数与结果、token；样例用量经去重应为 84。检查目标实例是否支持 ingestion v4，按证据决定是否启用 R8 等备用映射。
4. **验证入口鉴权。** 缺失和无效上报凭据被拒绝，有效凭据通过；云侧鉴权不可用时拒绝放行；入口路由不跳转至网页登录页，不能绕过鉴权直达 Collector。
5. **完成真实 App / SDK 验收。** 双端真实网络与构建分别执行含工具调用的一轮，核对真实消息和 provider 用量；检查限流、取消、断网、账号 / 区域切换与关闭行为。合成数据不能替代真实场景验收。
6. **记录交付证据。** 镜像 tag / digest、配置版本、目标 Langfuse 版本、环境、入口与限额、验收 trace ID、结果及负责人；通过后再更新交付状态。

## 6. 运行与回滚

- 监控接收 / 拒收 span、导出成功 / 失败、队列占用 / 丢弃、入口错误、CPU / 内存。内存队列在重启后不保留，队列满或重试耗尽可能丢弃；不承诺零丢失。
- 回滚时先控制新流量，准备上一已验证版本的镜像、配置与运行时凭据；设置对应的 `REGISTRY`、`BRIDGE_VERSION` 后，按第 4 节启动命令重新创建 Bridge 服务。远程镜像需先拉取，旧配置随旧镜像恢复。
- Langfuse 与现有业务栈的数据库、数据卷、容器及网络不由本仓库维护。Bridge 的发布、停止和回滚仅操作本项目的服务及专属网络。

## 7. 160 最小测试部署记录

2026-12-01 已部署到 `suuntotest-ai`（`172.18.0.160`）：

- 目录：`/opt/langfuse-otlp-bridge`；Compose 项目及专属网络均独立于现有业务服务。
- 镜像：`langfuse-otlp-bridge:822eecc-20261201`；基于 `822eecc` 加本次独立部署配置，包含 Collector 0.166.0。
- 端口：`127.0.0.1:4318`、`127.0.0.1:13133`，尚未提供公网 App 上报入口。
- 实测：健康接口、JSON 空批次、protobuf 空批次均返回 200；从 Bridge 网络命名空间访问 `172.18.0.110:8848/nacos/` 返回 200。空批次只验证接收入口，不验证字段改写和下游写入；Nacos 连通不代表服务发现或鉴权逻辑已实现。
- 下游：当次访问测试 Langfuse 的 `/api/public/health` 返回 502，实际 trace 写入和项目密钥有效性待下游恢复后验证。
- 运行记录存于部署目录的 `deployment-record.json`，不包含凭据。
