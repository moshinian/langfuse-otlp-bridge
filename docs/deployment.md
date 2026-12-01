# Langfuse Bridge 构建、部署与验收

更新日期：2026-12-01。Bridge 使用 Collector contrib 0.166.0，构建一个镜像、发布一个独立 Swarm 服务。客户端数据契约见 [OTLP 接入文档](otlp-integration.md)。

## 1. 发布链路

```text
langfuse_otlp_bridge_test（从 main 读取 Jenkinsfile）
  → 构建镜像并校验 Collector 配置
  → 推送 ACR
  → Publish over SSH：Suunto-APP-Cloud-China
  → 跳板机 → Swarm Manager 172.18.0.150
  → 独立 Stack langfuse-otlp-bridge → 节点 suuntotest-ai（172.18.0.160）
```

本项目仅借用集群、ACR 和既有 SSH 发布基础设施；不调用 Agent 的部署脚本，不加入业务服务网络，不管理其他服务的数据或容器。Stack 只有 `bridge` 一个服务、一个副本和自己的 overlay 网络，镜像内包含 Collector 配置，无需额外数据库或数据卷。

当前尚未接入云侧鉴权和公网入口，Stack 不发布 `4318`、`13133` 宿主机端口。部署脚本在任务网络内探测健康；首次迁移仅在新 Swarm 任务健康后停止本项目旧 Compose 容器。后续确定入口鉴权后再配置受控上报端口。

## 2. Jenkins Job 和配置

作业：`suunto-ai-cn-test/langfuse_otlp_bridge_test`，使用 Pipeline from SCM：

- 仓库：`https://github.com/moshinian/langgraph_otlp_bridge.git`。
- Branch Specifier：`*/main`。
- Script Path：`Jenkinsfile`。
- 开发在 `develop`，通过 PR 合并到 `main` 后供 Job 使用。

构建参数只有 `RELEASE_ACTION`：

| 选项 | 行为 |
| --- | --- |
| `BUILD`（默认） | 构建、校验并推送镜像，不发布服务 |
| `DEPLOY` | 构建并推送镜像，发布独立 Swarm Stack，再确认任务健康 |

复用已有凭据和基础设施：

| 名称 | 用途 |
| --- | --- |
| `Aliyun-ACR` | Jenkins Username/password，登录已有 ACR |
| `Suunto-APP-Cloud-China` | Publish over SSH 的既有跳板机连接配置 |
| `suunto-agent-1030-worker-ssh` | 已有 Secret file，仅用于登录 160 探测任务健康和清理本项目旧原型 |

只新增本项目的 `langfuse-otlp-bridge-test-env`，类型为 Secret file，内容为目标环境的两项运行配置：

```dotenv
LANGFUSE_TRACES_ENDPOINT=https://test-ai-telemetry.suunto-operations.cn/api/public/otel/v1/traces
LANGFUSE_AUTHORIZATION=Basic <项目PublicKey:SecretKey的Base64编码>
```

凭据在 `suunto-ai-cn-test` 文件夹可见的存储中维护。Basic 值由目标 Langfuse 项目的 Public Key 与 Secret Key 拼成 `PublicKey:SecretKey` 后编码；网页登录密码不能用于 OTLP。Swarm 的 `env_file` 会保留外层引号，鉴权值须按上例直接填写，不加引号；文件由 Docker 读取，不用 shell `source`。原环境的项目密钥是否适用于新实例需另行核实。

实际密钥不进 Git、镜像、日志或构建归档。Jenkins 临时发布目录、跳板机和 Manager 上的运行配置 / registry 凭据在流程结束时清理；Worker 私钥仅交给跳板机，不发送给 Manager。运行环境由 Swarm 服务配置保存。

## 3. 发布实现

- [Jenkinsfile](../Jenkinsfile)：检出源码，生成“提交前 12 位 + 构建号”版本，构建并推送，交给现有 SSH 插件。
- [build.sh](../deploy/build.sh)：构建单个镜像，使用合成环境变量和 `--network none` 执行真实 Collector `validate`；设置 `REGISTRY` 时推送镜像。
- [stack.yml](../deploy/stack.yml)：单服务、单副本、目标节点约束和独立 overlay 网络，限制 1 CPU / 768 MiB。
- [deploy.sh](../deploy/deploy.sh)：跳板机将小型发布包交给 Manager，由 Manager 登录 VPC registry 并执行原生 `docker stack deploy --with-registry-auth --detach=false`。部署最长等待 180 秒，再在目标任务网络内探测 `13133`。

公网 push 与 VPC pull 沿用现有 ACR。主机、节点、registry 和本项目控制目录集中在 Jenkinsfile 的 environment 段；后续换机器修改这些部署配置和对应 SSH 凭据即可，不改 Collector 或其他业务项目。

部署只保留构建 / 配置是否成功、Swarm 任务收敛及健康接口三个检查。健康成功只表示 Bridge 可运行，不代表下游 Langfuse 已收到 trace。

## 4. 本地构建与联调

本地构建不依赖 Jenkins 或真实运行凭据：

```bash
unset REGISTRY
BRIDGE_VERSION=dev ./deploy/build.sh
```

参考 [.env.example](../.env.example) 在仓库根目录准备 `.env`。本地使用 [docker-compose.yml](../deploy/docker-compose.yml)：

```bash
chmod 600 .env
REGISTRY= BRIDGE_VERSION=dev docker compose -f deploy/docker-compose.yml up -d --no-build --pull never
curl --fail --silent --show-error http://127.0.0.1:13133/
```

本地 Compose 使用独立项目网络，两个端口默认仅绑定 loopback。其 `.env` 不参与 Jenkins 发布；生产 / 测试的运行配置来自各自 Jenkins Secret file。

## 5. 运行和回滚

在 Manager 查看本项目：

```bash
docker stack services langfuse-otlp-bridge
docker service ps langfuse-otlp-bridge_bridge
docker service logs --tail 100 langfuse-otlp-bridge_bridge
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

测试 Langfuse 管理入口为 <https://test-ai-telemetry.suunto-operations.cn/auth/sign-in>，不是 App 的上报 URL。

2026-12-01 首次手工部署的记录：160 的 `/opt/langfuse-otlp-bridge` 中运行 Compose 原型 `langfuse-otlp-bridge:822eecc-20261201`，健康与双编码空批次返回 200，Bridge 网络访问 Nacos 返回 200；当次测试 Langfuse 健康接口返回 502。空批次不验证字段改写和实际写入，Nacos 连通不代表注册或鉴权逻辑已实现。后续以 Jenkins Swarm 发布结果为准。
