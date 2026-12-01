# langgraph_otlp_bridge

接收 App / SDK 的 OTLP traces，通过 OpenTelemetry Collector 适配字段并转发至 Langfuse。

## 当前实现

- OpenTelemetry Collector contrib `0.166.0`，单个镜像与服务 `langfuse-otlp-bridge`。
- 接收 OTLP/HTTP JSON 和 protobuf，处理 observation 类型、标签、用量去重及 metadata。
- 测试环境采用阿里云内同机部署，Bridge 与 Langfuse 通过 Docker 网络通信。
- App 上报凭据由入口调用业务云接口验证；鉴权接线、HTTPS 上报路由及端口收口尚待完成。

## 构建

```bash
unset REGISTRY
BRIDGE_VERSION=0.2.0 ./deploy/build.sh
```

版本号为示例。脚本构建镜像并执行无网络的 Collector 配置校验；只有显式设置 `REGISTRY` 时才推送镜像。配置校验不代表实际 Langfuse 写入或 App 联调已通过。

## 文档

- [构建、部署与验收](docs/deployment.md)
- [SDK / App OTLP 接入契约](docs/otlp-integration.md)
- [合成 trace 样例](docs/examples/make_trace.py)
- [Collector 配置](config/collector-langfuse.yaml)

运行时的 Langfuse endpoint 和项目鉴权值通过根目录 `.env` 注入。真实 `.env`、凭证文档及运行缓存不提交到仓库。
