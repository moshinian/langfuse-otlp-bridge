# Bridge 实施方案与当前状态

文档整理于 2026-12-11。一个专用 API 加现有 OpenTelemetry Collector，独立 Stack、独立发布，无数据库或额外通用网关。公网使用独立域名的 HTTPS 反向代理，内网复用集群网络，通过 Nacos SDK 查询和订阅云鉴权实例，Bridge 不注册自身。

## 1. 调用链路

```text
App / SDK
  │ HTTPS POST /v1/traces + STTAuthorization
独立域名反向代理（TLS 终止，保留路径）
  │ 内网 HTTP /v1/traces
Bridge API ── Nacos 服务发现 ── 内网云鉴权接口
  │ 仅 HTTP 200 + JSON true 才继续
Collector（字段映射、导出队列与重试）
  │ 服务端 Langfuse 项目密钥
Langfuse
```

云鉴权仅使用内网实例，没有公网入口或公网回退。测试环境 Nacos 为 `172.18.0.110:8848`、namespace=test、group=DEFAULT_GROUP，服务名为 `cloud-application-apiextension`，路径为 `/apiextension/api/agentdata/data/auth`。API 发送 GET，将 user key 原样放入 STTAuthorization，不加 Bearer；false 表示无效凭据，HTTP、格式、发现或连接异常均拒收。

## 2. 模块职责

Python 接入服务源码位于 `src/bridge_service/`，直接从源码运行，不打包安装本项目。所有依赖统一维护在 `requirements.txt`，包含运行依赖及 pytest、Ruff；本地和镜像安装同一份清单，`pyproject.toml` 仅保留 pytest 和 Ruff 配置。镜像仅安装第三方 wheel，通过 `PYTHONPATH=/app/src` 加载源码，无 setuptools 构建依赖，也不生成项目的 `.egg-info`。Collector 组件继续负责 OTLP 处理与导出。

- `app.py`：HTTP 路由、输入边界、并发和总超时、应用生命周期。
- `cloud_auth.py`：SDK 生命周期、健康实例查询与订阅，选择实例并通过内网 HTTP 校验用户凭据。
- `config.py`：配置读取与必要校验。
- `langfuse_io.py`：鉴权后为标准 GenAI `parts` 消息补充 Langfuse 展示属性，保留原消息，JSON / protobuf 使用相同规则。
- `forwarder.py`：有界字节转发和 OTLP 响应透传，不承担字段转换。
- `config/collector-langfuse.yaml`：observation 类型、标签、用量与 metadata 的字段适配管道。
- `deploy/`：API / Collector 镜像、本地 Compose、独立 Swarm Stack 和既有 Jenkins 发布脚本。

字段转换的边界固定为：API 只处理嵌套消息的 Langfuse 展示兼容；Collector 负责类型、标签、用量、metadata 和导出。同一规则不在两处重复实现。展示适配只在输入解析和序列化边界容忍不合法数据；转换逻辑中的意外错误正常抛出，不静默当作适配成功。

使用普通函数、配置数据结构和应用工厂，不增加 Manager、Provider 或插件框架。API 与 Collector 同版本构建，Langfuse 数据与生命周期由运维独立管理。

## 3. 网络与服务发现

API 同时连接本项目 overlay 与可配置的集群网络（测试为 `suunto_net`）；Collector 仅连接项目网络。集群网络让 API 可直连 Nacos 返回的业务实例地址；注册行为本身不建立网络连通性。

API 容器监听 HTTP 8443，通过宿主机发布端口供 HTTPS 反向代理调用。反向代理使用宿主机地址，默认 `172.18.0.161:8443`，不依赖 Bridge 自身的 Nacos 注册。不使用其他项目的应用、配置、数据卷或服务生命周期。迁移时修改节点、内网地址、发布端口、集群网络和 Nacos 参数即可。

`/healthz` 只检查进程。`/readyz` 要求云鉴权适配器已装配且 Collector 健康；探活不调用真实用户鉴权。启用云鉴权时，启动阶段先连接 Nacos SDK；连接失败则启动失败，由进程管理器重启。运行中通过 SDK 的 `list_instances(subscribe=True, healthy_only=True)` 使用订阅缓存和更新推送；每次请求仍调用真实云鉴权，不缓存鉴权结果。关闭磁盘旧缓存加载，接受空实例列表更新。Nacos 暂时断连时 SDK 可能继续返回已有缓存地址，重连由 SDK 管理；无可用实例或实际鉴权失败时拒收。

## 4. 请求边界

| 情况 | 入口行为 |
| --- | --- |
| 缺失、重复、非法或无效凭据 | 401，不进入 Collector |
| 鉴权服务未配置、发现失败、鉴权异常或总处理超时 | 503，不进入 Collector |
| 原始或展示适配后的请求正文超过默认 1 MiB | 413 |
| 非 JSON/protobuf 或压缩请求 | 415 |
| 处理中请求超过默认 16 个 | 503，不增加等待队列 |
| Collector 连接异常或超时 | 502 / 504 |
| Collector 已返回响应 | 保留状态、原始字节、编码和 Retry-After，包括 partialSuccess |

每次出站发现和鉴权默认超时 3 秒，总请求默认超时 30 秒。实例发现改走 SDK gRPC，不再适用原 HTTP 发现响应的 64 KiB 限制；鉴权响应上限 64 字节，Collector 响应上限 4 MiB。出站请求不跟随重定向；用户凭据只发给发现出的鉴权实例，不传到 Nacos 或 Collector。日志不记录用户凭据、OTLP 正文或上游异常原文。

这不是完整的用户配额系统。通过凭据校验不代表正文中的 user.id 已与凭据绑定；可信归属约束另行定义。API 无持久队列，Collector 使用内存队列，不承诺零丢失或 exactly-once。

## 5. Langfuse 列表展示兼容

Langfuse 3.150.0 的列表 `compact` 接口只提取消息顶层 `content`，对仅有 `role + parts` 的标准消息可能返回空，完整详情仍有内容。Bridge API 在鉴权及请求体检查后添加派生的 `langfuse.observation.input/output`，不要求客户端发送厂商字段，也不修改原始 `gen_ai.input.messages` / `gen_ai.output.messages`。

- 纯文本 parts 按顺序连接为 `content`，原有 role、parts、finish_reason 等字段完整保留。
- 包含工具调用、图片或未知 part 时，`content` 使用完整 parts 的 JSON 字符串，便于列表查看；不丢弃结构化内容。
- 已有消息 `content` 或已有 Langfuse input/output 属性时优先保留；没有消息、空 parts 或无法解析的消息不会生成内容。
- JSON 与 protobuf 均支持；protobuf 使用官方生成的数据类型，保留未知字段。未发生适配的请求按原字节转发。原始与适配后请求体均受同一大小上限约束，超限返回 413。

该适配随 API 镜像发布，只影响新上报的数据，不回填历史 trace。已有内容的历史记录仍可在详情查看；本来未上报消息的记录不会自动产生输入输出。生产入口、鉴权和 Collector 导出方式保持现有配置。

## 6. 发布与验收记录

历史发布、验证范围与待验收场景统一维护在[部署文档](deployment.md#6-端到端验收与环境记录)。上游开发使用[Langfuse 一期观测需求与上报接入规范](otlp-integration.md)，按实际执行采集标准字段，页面适配由服务端维护。
