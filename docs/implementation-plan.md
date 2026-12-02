# Bridge 实施方案与当前状态

更新日期：2026-12-01。一个专用 API 加现有 OpenTelemetry Collector，独立 Stack、独立发布，无数据库或额外通用网关。复用业务网关 HTTPS 与集群网络，按参考项目 Memory 的方式向 Nacos 注册可达入口。

## 1. 调用链路

```text
App / SDK
  │ HTTPS POST /telemetry/v1/traces + STTAuthorization
业务网关（anon 放行，StripPrefix=1）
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
- `auth.py`：Nacos 健康实例查询，选择实例并通过内网 HTTP 校验用户凭据。
- `config.py`：配置读取与必要校验。
- `forwarder.py`：有界原始字节转发和 OTLP 响应透传，不解析 span。
- `nacos.py`：就绪后注册，故障注销、恢复重试，退出时清理；SDK 管理临时实例连接与续期。
- `config/collector-langfuse.yaml`：唯一的 span 字段适配管道。
- `deploy/`：API / Collector 镜像、本地 Compose、独立 Swarm Stack 和既有 Jenkins 发布脚本。

使用普通函数、配置数据结构和应用工厂，不增加 Manager、Provider 或插件框架。API 与 Collector 同版本构建，Langfuse 数据与生命周期由运维独立管理。

## 3. 网络与注册

API 同时连接本项目 overlay 与可配置的集群网络（测试为 `suunto_net`）；Collector 仅连接项目网络。集群网络让 API 可直连 Nacos 返回的业务实例地址；注册行为本身不建立网络连通性。

API 容器监听 HTTP 8443，通过宿主机发布端口供业务网关调用。注册服务名为 `langfuse-otlp-bridge`，登记宿主机内网 IP 和实际发布端口，默认 `172.18.0.161:8443`。不注册不可达的临时容器地址，不使用其他项目的应用、配置、数据卷或服务生命周期。迁移时修改节点、内网地址、发布端口、集群网络和 Nacos 参数即可。

`/healthz` 只检查进程。`/readyz` 要求云鉴权适配器已装配且 Collector 健康；探活不调用真实用户鉴权。真实请求仍逐次发现和鉴权，不缓存结果。Nacos 注册失败会重试。

## 4. 请求边界

| 情况 | 入口行为 |
| --- | --- |
| 缺失、重复、非法或无效凭据 | 401，不进入 Collector |
| 鉴权服务未配置、发现失败、鉴权异常或总处理超时 | 503，不进入 Collector |
| 请求正文超过默认 1 MiB | 413 |
| 非 JSON/protobuf 或压缩请求 | 415 |
| 处理中请求超过默认 16 个 | 503，不增加等待队列 |
| Collector 连接异常或超时 | 502 / 504 |
| Collector 已返回响应 | 保留状态、原始字节、编码和 Retry-After，包括 partialSuccess |

每次出站发现和鉴权默认超时 3 秒，总请求默认超时 30 秒。发现响应上限 64 KiB，鉴权响应上限 64 字节，Collector 响应上限 4 MiB。出站请求不跟随重定向；用户凭据只发给发现出的鉴权实例，不传到 Nacos 或 Collector。日志不记录用户凭据、OTLP 正文或上游异常原文。

这不是完整的用户配额系统。通过凭据校验不代表正文中的 user.id 已与凭据绑定；可信归属约束另行定义。API 无持久队列，Collector 使用内存队列，不承诺零丢失或 exactly-once。

## 5. 当前验证与发布状态

- 54 项本地测试通过，覆盖入口边界、双编码转发、异常拒收、发现与鉴权、凭据隔离，以及注册生命周期；Nacos SDK 有上游 Pydantic 弃用警告。
- 已在 160 的临时诊断容器中接入 suunto_net，经 Nacos 发现实例并直连内网鉴权接口，有效凭据为 true，无效和缺失凭据为 false，均 HTTP 200；临时容器已清理。本次实际鉴权函数也已在该内网容器中调用真实 Nacos 与鉴权服务，确认有效凭据为 true、无效凭据为 false。
- 此前 API / Collector 两个本地镜像构建与无网络装配检查通过，Compose / Swarm 使用合成凭据渲染通过。当前部署目标调整为 161，任务位置、业务网络和数据送达以迁移后的实际验收为准。
- 当前线上仅有旧 Collector。API、内网鉴权与注册的本次变更需先提交 develop → PR → 用户合并 main，再通过 Jenkins DEPLOY 发布。
- 网关路由由用户配置，部署后验证公网缺失/无效凭据拒收、有效凭据双编码上报、Nacos 实例及 Langfuse 查询。真实 App/SDK 联调与生产网络仍需分别验收，不能用合成样例代替。

具体参数、用户维护的网关片段和发布方法见 [部署文档](deployment.md)，客户端字段契约见 [OTLP 接入文档](otlp-integration.md)。
