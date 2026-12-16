# langfuse-otlp-bridge

接收 App / SDK 的 OTLP traces，通过 OpenTelemetry Collector 适配字段并转发至 Langfuse。

## 当前实现

- OpenTelemetry Collector contrib `0.166.0` 保留为数据处理服务，新增轻量 `bridge_service` HTTP 入口。
- 接收 OTLP/HTTP JSON 和 protobuf，处理 observation 类型、标签、用量去重及 metadata。
- API 为 `parts` 消息生成 Langfuse 专用输入输出，兼容列表摘要显示；原始 `gen_ai.*` 消息保留，SDK/App 无需改变上报格式。适配行为与历史验证见部署文档。
- Jenkins 构建 API / Collector 两个镜像，独立 Swarm Stack 中各一个副本；通过配置的地址访问 Langfuse，可同机部署和独立迁移。
- 部署目标为阿里云 161 主机，通过原 Jenkins 流程发布；生命周期独立于现有 Agent、Memory、MCP 等服务。
- API 通过 Nacos 发现业务云鉴权服务，再经集群内网校验 STTAuthorization；只有 HTTP 200 且 JSON true 才转发。无效凭据返回 401，发现或鉴权异常返回 503。未配置鉴权服务时保持拒收。
- 公网上报入口为 `POST https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces`，由独立域名的 HTTPS 反向代理转发到 API 的 `/v1/traces`，不经过业务 Gateway。API 接入集群网络完成云鉴权，使用 Nacos SDK 查询和订阅云侧实例，不注册 Bridge 自身；Collector 仅连接项目自己的网络。

Job 从 `main` 拉取代码，开发分支为 `develop`。复用现有 Publish over SSH 通道与 ACR，发布配置和 Stack 与 Agent 等业务项目分开。`deploy/docker-compose.yml` 保留用于本地联调。

## 161 部署位置约束

Collector（`bridge`）和 API（`api`）两个服务均使用以下 Swarm 调度约束：

```yaml
deploy:
  placement:
    constraints:
      - node.labels.workload == ai-observability
```

**这是对本项目服务运行位置的限制：只能运行在带有 `workload=ai-observability` 标签的节点上。只有该标签仅配置在 161 时，两个服务才会只部署到 161；它不限制 Jenkins 在哪里运行，也不会自动给节点打标签。**

Swarm Manager 根据该条件选择节点并安排容器运行。没有满足条件且可调度的节点时，服务会等待，不会自动部署到无标签的机器；如果其他节点也具有同一标签，它们也会成为可选部署位置。

161 需已入群、状态为 `Ready / Active`，且该标签只属于 161。Jenkins 使用原发布链路更新同一个 Stack，并以 `172.18.0.161` 做健康检查；部署后还需验证任务位置、`suunto_net` 云鉴权连通性和 Langfuse 数据送达。

迁移沿用同一个 Stack，160 上的旧任务由 Swarm 更新替换，切换期间可能短暂中断。161 验收成功后，确认 160 不再运行本项目的 API 和 Collector，确认旧版本 Bridge 的 Nacos 临时实例随退出注销或过期；其他服务和数据不属于本项目清理范围。配置变更不代表线上迁移已完成，以 Jenkins 发布和验收结果为准。

## 发布记录

[部署文档](docs/deployment.md#6-端到端验收与环境记录)集中记录发布历史及验证范围。2026-12-04 的 Jenkins #6 验收已覆盖合成 JSON / Protobuf 公网链路。真实设备、分批乱序及容量场景仍需验收，历史记录不表示本次重新探测了线上环境。

## 构建

```bash
unset REGISTRY
BRIDGE_VERSION=0.2.0 ./deploy/build.sh
```

版本号为示例。脚本构建两个镜像，执行无网络的 Collector 配置校验和 API 装配检查；只有显式设置 `REGISTRY` 时才推送镜像。这些检查不代表实际云鉴权、Langfuse 写入或 App 联调已通过。

API 直接从 `src/bridge_service` 运行，不打包安装本项目。所有依赖统一维护在 `requirements.txt`，包含运行依赖及 pytest、Ruff；本地和镜像安装同一份清单。`pyproject.toml` 仅维护测试与代码检查配置。使用 Python 3.11 或以上版本。

API 本地检查：`python3 -m venv .venv`，再执行 `.venv/bin/pip install --only-binary=:all: -r requirements.txt`、`.venv/bin/pytest -q`、`.venv/bin/ruff check src tests`。源码启动命令见部署文档。

## 文档

- [实施方案、项目目录与分阶段职能](docs/implementation-plan.md)
- [构建、部署与验收](docs/deployment.md)
- [Jenkins 流水线](Jenkinsfile)（BUILD / DEPLOY）与 [Swarm Stack](deploy/stack.yml)
- [Langfuse 一期观测需求与上报接入规范](docs/otlp-integration.md)（供 SDK/APP 和 Bridge 开发者使用，包含观测需求、调用链示意、字段规范、JSON 示例和验收标准）
- [合成 trace 样例](docs/examples/make_trace.py)
- [Collector 配置](config/collector-langfuse.yaml)

参考 [.env.example](.env.example) 在根目录准备 `.env`，注入目标 Langfuse endpoint 和项目鉴权值。真实 `.env`、凭证文档及运行缓存不提交到仓库。
