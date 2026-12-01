# Langfuse Bridge 构建、部署与验收

更新日期：2026-12-01。当前实现为 OpenTelemetry Collector contrib 0.166.0，单个镜像 `langfuse-otlp-bridge`、单个 Compose 服务 `langfuse-otlp-bridge`。客户端数据契约见 [OTLP 接入文档](otlp-integration.md)。

## 1. 部署环境与当前状态

测试环境采用阿里云内的同机部署：Langfuse 与 Bridge 共享 Docker 网络，Bridge 通过内部服务地址投递 traces。App 经公网 HTTPS 入口上报；入口使用 App 携带的凭据调用云侧鉴权接口，验证通过后才转发给 Collector。

```text
App / SDK
    │ 公网 HTTPS，POST /v1/traces
    ▼
入口层（TLS、云侧鉴权、限流）──→ 业务云鉴权接口
    │ 验证通过，受控 HTTP :4318
    ▼
Collector Bridge ──同机 Docker 网络──→ Langfuse :3000
```

Langfuse 管理入口为 <https://test-ai-telemetry.suunto-operations.cn/auth/sign-in>。登录页面可访问不代表 Bridge 的 `/v1/traces` 已配置，也不代表项目密钥和 trace 写入已验证。

| 项目 | 当前实现 / 待办 |
| --- | --- |
| 构建 | `deploy/build.sh` 构建单个 Collector 镜像，并执行真实 Collector `validate` |
| 接收与适配 | OTLP/HTTP `4318`；配置支持 JSON / protobuf，启用 R1、R3–R6，R7 / R8 保持注释；目标环境仍需验证运行效果 |
| Langfuse 导出 | 完整 traces endpoint、Basic 鉴权、protobuf、ingestion v4 请求头、无压缩；需核实目标实例支持及实际送达 |
| Docker 网络 | Compose 引用已有的 `langfuse_default`，默认目标为 `langfuse-web:3000`；新部署机需核对实际网络和服务名 |
| App 鉴权 | 已确定复用业务云鉴权；入口代码尚未实现，完整接口地址、参数、成功判定及凭据头映射待提供 |
| HTTPS 与访问范围 | 由入口提供；当前 Compose 仍将 `4318`、`13133` 发布到宿主机所有地址，公网开放前必须收口 |
| 队列与重试 | 内存队列、有界重试、memory limiter、batch；资源、入口限额和告警需按负载配置 |
| 验收 | 配置校验与镜像构建通过不等于线上交付；双编码、字段改写、App 鉴权和实际 Langfuse 写入仍需验收 |

生产环境需要独立确认网络、项目密钥、入口和云侧鉴权配置；测试环境通过不能替代生产验收。

## 2. 部署前准备

以下命令从仓库根目录执行，需要 Docker 和 Docker Compose。发布版本统一通过 shell 环境变量 `BRIDGE_VERSION` 指定；未指定时为 `dev`，不读取版本文件。

1. 在目标主机确认 Langfuse 服务已运行，并检查网络：

   ```bash
   docker network inspect langfuse_default --format '{{.Name}}'
   ```

   Compose 使用外部网络，不会创建该网络。若新环境网络名不同，修改 `deploy/docker-compose.yml` 中的 `networks.langfuse.name`；同时核对 Langfuse 在该网络内的服务名和端口。

2. 在仓库根目录准备 `.env`，仅填写运行时配置：

   ```dotenv
   LANGFUSE_TRACES_ENDPOINT=http://langfuse-web:3000/api/public/otel/v1/traces
   LANGFUSE_AUTHORIZATION="Basic <项目PublicKey:SecretKey的Base64编码>"
   ```

   鉴权值由目标 Langfuse 项目的 Public Key 和 Secret Key 生成，编码内容为 `PublicKey:SecretKey`，前缀为 `Basic `。原环境的密钥是否适用于新实例需另行核实。两个值均须非空；不要使用网页登录密码。容器内的 `127.0.0.1` 指向容器自身。

   ```bash
   chmod 600 .env
   docker compose -f deploy/docker-compose.yml config --quiet
   ```

   `.env` 已被 Git 和 Docker 构建上下文忽略，凭证文档也不进入构建上下文。不要输出完整 Compose 配置到公共日志，以免暴露注入的凭据。

3. 确定公网入口和云侧鉴权接线。App 上报凭据与 Bridge 出站的 Langfuse Basic 凭据分别使用；上报凭据不写入 trace 或日志。云侧接口示例使用 `STTAuthorization`，App 入站头名与该头的映射需要按正式接口约定落实。调用超时或接口不可用时拒绝放行，并按已约定的错误语义返回客户端。

4. 按入口位置限制端口。入口在宿主机时可将 `4318` 绑定 loopback；入口是容器时通过受控 Docker 网络访问。`13133` 仅供内部监控。开放公网前验证鉴权和限流，确保外部无法绕过入口直接访问 Collector。以下启动命令用于已具备这些访问限制的环境或受控网络联调。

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

从镜像仓库部署时，在目标主机准备好 `.env` 和 Docker 网络，然后执行：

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
- Langfuse 的数据库、数据卷和容器不由本仓库维护；Bridge 的发布与回滚仅操作 `langfuse-otlp-bridge` 服务，外部网络保留。
