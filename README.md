# langgraph_otlp_bridge

接收 App / SDK 的 OTLP traces，通过 OpenTelemetry Collector 适配字段并转发至 Langfuse。

## 当前实现

- OpenTelemetry Collector contrib `0.166.0` 保留为数据处理服务，新增轻量 `bridge-api` HTTP 入口。
- 接收 OTLP/HTTP JSON 和 protobuf，处理 observation 类型、标签、用量去重及 metadata。
- Jenkins 构建 API / Collector 两个镜像，独立 Swarm Stack 中各一个副本；通过配置的地址访问 Langfuse，可同机部署和独立迁移。
- 测试部署借用阿里云 160 主机及其访问 Nacos / 业务云的网络条件，生命周期独立于现有 Agent、Memory、MCP 等服务。
- API 通过 Nacos 发现业务云鉴权服务，再经集群内网校验 STTAuthorization；只有 HTTP 200 且 JSON true 才转发。无效凭据返回 401，发现或鉴权异常返回 503。未配置鉴权服务时保持拒收。
- 公网 HTTPS 复用现有业务网关，POST /telemetry/v1/traces 转到 API 的 /v1/traces。API 额外接入可配置的集群网络并发布内网 HTTP 端口，按就绪状态注册 Nacos；Collector 仅连接项目自己的网络。

Job 从 `main` 拉取代码，开发分支为 `develop`。复用现有 Publish over SSH 通道与 ACR，发布配置和 Stack 与 Agent 等业务项目分开。`deploy/docker-compose.yml` 保留用于本地联调。

## 构建

```bash
unset REGISTRY
BRIDGE_VERSION=0.2.0 ./deploy/build.sh
```

版本号为示例。脚本构建两个镜像，执行无网络的 Collector 配置校验和 API 装配检查；只有显式设置 `REGISTRY` 时才推送镜像。这些检查不代表实际云鉴权、Langfuse 写入或 App 联调已通过。

API 本地检查：`python3 -m venv .venv`，再执行 `.venv/bin/pip install -e '.[test]'`、`.venv/bin/pytest -q`、`.venv/bin/ruff check src tests`。

## 文档

- [实施方案、项目目录与分阶段职能](docs/implementation-plan.md)
- [构建、部署与验收](docs/deployment.md)
- [Jenkins 流水线](Jenkinsfile)（BUILD / DEPLOY）与 [Swarm Stack](deploy/stack.yml)
- [SDK / App OTLP 接入契约](docs/otlp-integration.md)
- [合成 trace 样例](docs/examples/make_trace.py)
- [Collector 配置](config/collector-langfuse.yaml)

参考 [.env.example](.env.example) 在根目录准备 `.env`，注入目标 Langfuse endpoint 和项目鉴权值。真实 `.env`、凭证文档及运行缓存不提交到仓库。
