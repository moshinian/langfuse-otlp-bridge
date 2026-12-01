# langgraph_otlp_bridge

接收 App / SDK 的 OTLP traces，通过 OpenTelemetry Collector 适配字段并转发至 Langfuse。

## 当前实现

- OpenTelemetry Collector contrib `0.166.0`，单个镜像与服务 `langfuse-otlp-bridge`。
- 接收 OTLP/HTTP JSON 和 protobuf，处理 observation 类型、标签、用量去重及 metadata。
- Bridge 使用独立的 Compose 项目和网络，通过配置的 HTTP(S) 地址访问 Langfuse；可独立迁移到其他主机。
- 测试部署借用阿里云 160 主机及其访问 Nacos / 业务云的网络条件，生命周期独立于现有 Agent、Memory、MCP 等服务。
- App 上报凭据由入口调用业务云接口验证；鉴权接线和 HTTPS 上报路由尚待完成，当前默认仅监听本机。

当前 Jenkins 流水线为已验证的 SSH / Compose 发布原型。Job 约定从 `main` 拉取代码，开发分支为 `develop`；独立 Swarm Stack 发布改造将在本次 PR 合并后继续。

## 构建

```bash
unset REGISTRY
BRIDGE_VERSION=0.2.0 ./deploy/build.sh
```

版本号为示例。脚本构建镜像并执行无网络的 Collector 配置校验；只有显式设置 `REGISTRY` 时才推送镜像。配置校验不代表实际 Langfuse 写入或 App 联调已通过。

## 文档

- [构建、部署与验收](docs/deployment.md)
- [Jenkins 流水线](Jenkinsfile)（独立 BUILD / DEPLOY）
- [SDK / App OTLP 接入契约](docs/otlp-integration.md)
- [合成 trace 样例](docs/examples/make_trace.py)
- [Collector 配置](config/collector-langfuse.yaml)

参考 [.env.example](.env.example) 在根目录准备 `.env`，注入目标 Langfuse endpoint 和项目鉴权值。真实 `.env`、凭证文档及运行缓存不提交到仓库。
