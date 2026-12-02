# SDK / App owner：OTLP 上报接入文档

契约版本：1.0；部署说明更新于 2026-12-02。实现选型：OpenTelemetry Collector Bridge。构建、启动与服务验收见 [部署文档](deployment.md)。

**用途：双方按此文档开发和联调。** 当前公网入口已上线，合成 JSON trace 的鉴权、接收和 Langfuse 查询已验证；现有 SDK 的采集完整性、真实设备和 protobuf 经新域名上报仍需联合验收。

## 1. 责任边界

```text
SDK 自有 Agent 数据 ─┐
                    ├→ 公网 HTTPS /v1/traces → 独立域名反向代理 → bridge_service → Collector → Langfuse
App 自有埋点数据 ────┘                         云鉴权       字段归一
```

| 责任方 | 负责内容 |
| --- | --- |
| SDK owner | SDK 内 Agent、模型请求、工具调用、消息、用量的采集；自身导出器、队列和生命周期 |
| App owner | App 自有埋点、身份与会话上下文、其自有导出器；参与客户端鉴权接线 |
| Bridge owner | OTLP 接收、厂商字段映射、Langfuse 项目路由与密钥、转发与服务指标 |
| Bridge owner / 运维 | HTTPS 反向代理、入口保护、部署与维护 |
| 业务云 | 维护内网鉴权服务及其 Nacos 注册，提供集群网络访问条件 |

SDK 和 App 可以独立上报；各自只采集所属范围。SDK 接入不以 App 新增重复业务埋点为前提。客户端如何取得现有用户身份和上报凭据，由对应 owner 使用已有能力落实。

同一事件只指定一个采集 owner。双方使用不同 `service.name` / instrumentation scope，避免重复导出同一批 span。不要覆盖对方的全局 TracerProvider。若需要同一条跨组件 trace，应另外约定真实 SpanContext 的传递；相同 `user.id` 或 `session.id` 不会自动拼接 trace。

客户端只依赖中立 OTLP，不发送 `langfuse.*` / `braintrust.*`，不持有 Langfuse public/secret key，不选择 Langfuse 项目。本文的 `suunto.*` 是双方约定的扩展，非 OTel 标准字段。

## 2. 当前接入参数

现阶段只维护一套接入参数，不区分环境；凭据通过受控渠道发放，不填进文档。

| 参数 | 当前约定 / 待交付值 |
| --- | --- |
| 部署位置 | 中国区；Bridge 独立部署于阿里云 161 主机，使用既有 Nacos / 业务云网络；目标 Langfuse 由服务端配置 |
| Langfuse 管理入口 | `http://172.18.0.161:3000/auth/sign-in`；内网管理页面，本地通过 SSH 转发访问，不是 App 上报地址 |
| 完整 traces URL | `https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces`；已通过合成 JSON trace 服务端验收 |
| 客户端鉴权 | `STTAuthorization` 原样传入，不加 Bearer；API 从 Nacos 发现内网鉴权实例，HTTP 200 + JSON true 才接受，false 返回 401，发现或鉴权异常返回 503 |
| 通道路由头 | 默认不要求；若入口需要，再明确名称和值，例如 `x-suunto-telemetry-channel` |
| 身份与项目绑定 | 由服务端受信任配置确定，不能凭客户端 `user.id` 或标签授权 |
| 请求体 / 单 span / 内容长度上限 | API 原始及展示适配后的正文均限制为默认 1 MiB，公网限额待验收；单 span 和内容长度仍由采集方按契约控制 |
| 请求速率与配额 | API 已有并发上限及超时，过载返回 503；用户速率配额和公网参数待确认 |
| 压缩 | 首次联调不压缩；启用 gzip 前验证完整入口链路 |
| 接受的数据范围与采样 | 测试用合成数据、100% 采样；实际内容开关、生产采样及超限策略由双方确认 |
| 部署版本与支持人 | Bridge 镜像 `d4601829a727-4`（Jenkins #4）；目标 Langfuse 版本与支持人待补充 |

Langfuse 的登录页面和 `/api/public/otel/v1/traces` 均不是本契约的客户端上报地址。公网 HTTPS 由独立域名的反向代理提供，保留 `/v1/traces` 路径转到 Bridge API，不经过业务 Gateway；逐请求鉴权由 API 完成。Collector 不发布宿主机端口。公网 `/healthz` 保持可访问，但健康检查成功不能代替上报鉴权和数据送达验证。

App 继续使用已有业务身份凭据，由入口调用云侧接口验证；凭据获取、刷新、失效及上报头名在联调前确认。上报凭据不包含 Langfuse 项目密钥，不写入 trace 或日志。缺失配置应停用上报并产生内容无关诊断，不切到其他区域。

## 3. HTTP 接口

| 项目 | 约定 |
| --- | --- |
| 方法与路径 | 公网与 API 内部均为 `POST /v1/traces`，新域名不加 `/aitelemetry` 或 `/telemetry` 前缀 |
| protobuf | `Content-Type: application/x-protobuf`；适用于现有 JVM / Android 导出器 |
| JSON | `Content-Type: application/json`；适用于现有 iOS 导出器及联调 |
| 请求消息 | `ExportTraceServiceRequest`，两种编码表达相同的 OTLP 数据 |
| 鉴权 | 按接入参数表设置；与 `Content-Type` 分开 |
| 首期范围 | 仅 traces；不交付 gRPC、metrics、logs 或 Scores API |

OTLP 的 JSON 不是任意业务 JSON，结构为 `resourceSpans → scopeSpans → spans`。字段用 lowerCamelCase；trace ID 为 32 位十六进制，span ID 为 16 位十六进制，均不可全零。纳秒时间戳与 `intValue` 使用十进制字符串；枚举使用数字。参考 [OTLP 规范](https://opentelemetry.io/docs/specs/otlp/)。

优先使用平台已有 OTLP/HTTP exporter。若 exporter 支持标准环境变量：

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf
```

traces 专用 endpoint 使用完整路径；通用 `OTEL_EXPORTER_OTLP_ENDPOINT` 通常会追加 `/v1/traces`，两者不要混淆。移动端不保证读取进程环境变量，owner 应通过相应配置 API 传入。见 [OTLP exporter 配置规范](https://opentelemetry.io/docs/specs/otel/protocol/exporter/)。

现有 SDK sample 的 `SUUNTO_AI_TRACE_ENDPOINT` 也是完整 URL，鉴权参数为成对的 `SUUNTO_AI_TRACE_AUTH_HEADER` / `SUUNTO_AI_TRACE_AUTH_VALUE`；这些是该 sample 的配置项，不要求 App 使用同名 API，也不表示生产 SDK 已自动接线。

## 4. 身份、层级和基础字段

以下“必填”是本项目对适用场景的验收要求，不代表 OTLP 协议全部强制要求。

| 位置 | 字段 | 要求 |
| --- | --- | --- |
| Resource | `service.name` | 必填；SDK、App 区分，例如 `suunto-ai-sdk`、`suunto-mobile-app` |
| Resource | `service.version` | 必填；对应组件版本 |
| Scope | `name`、`version` | 标识采集组件及其版本 |
| Span | `traceId`、`spanId`、`name`、起止时间 | 必填；使用实际执行产生的 ID 和时间 |
| Span | `parentSpanId` | 子 span 必填；真正根 span 省略，不能为丢失的父节点伪造新根 |
| Span 属性 | `user.id` | 有用户上下文时必填；使用业务不透明 ID，不使用手机号等展示信息 |
| Span 属性 | `session.id`、`gen_ai.conversation.id` | 对话场景必填，两者使用同一会话 ID；不要每次请求重新生成会话 ID |
| Span 属性 | `suunto.trace.id` | 可选，SDK 自有回合关联 ID；不能替代 OTLP trace ID |
| Span 属性 | `suunto.trace.tags` | 可选，字符串数组，如平台、产品、测试标识；建议每条 span 都携带 |

同一 trace 的 user、session 和标签保持一致，并由客户端传播到各 span。Resource 随相应 `resourceSpans` 分组携带；Bridge 不根据其他 span 推断缺失身份。正文用户标识的省略不代表允许匿名上报，所有请求仍需有效的 `STTAuthorization`。

一轮 Agent 执行对应一个 trace；多轮对话用 session 关联。示例结构：

```text
chat_turn                    invoke_workflow，根，当前回合输入 / 最终输出
└─ coach.run                 invoke_workflow，Agent 执行范围
   ├─ chat example-model     chat，第 1 次模型请求，返回 tool_call
   ├─ uppercase              execute_tool，实际工具执行
   └─ chat example-model     chat，第 2 次模型请求，返回最终答案
```

`gen_ai.operation.name` 分别使用 `invoke_workflow`、`invoke_agent`、`chat`、`execute_tool`。现有 SDK 的 `coach.run` 使用 `invoke_workflow`，Bridge 将其映射为 Agent。工具 span 的实际父节点可以是 Agent；不要为了 UI 外观改写其真实父子关系。模型返回的 tool call ID 使用 `gen_ai.tool.call.id`，它与 OTLP span ID 是两个不同概念。

App 的非 GenAI 埋点使用正常 OTLP span 及相应语义字段，不强行补 `gen_ai.*`；仅对实际发生的 Agent、模型和工具操作使用本节约定。

正常结束可使用 OTLP status `0`（UNSET）或 `1`（OK）；失败使用 `2`（ERROR）并提供不含用户内容的 `error.type`。取消场景沿用现有契约：status ERROR、`error.type=cancelled`，由 Bridge 映射取消等级。结束后导出完整 span，不通过反复发送同一 span 的未完成版本模拟更新；流式响应在该请求完成后汇总导出。

## 5. 消息、工具和用量

### 5.1 内容覆盖

内容采集启用且数据可获得时，应覆盖下表。仅实现 OTLP 传输并不自动获得这些数据。

| 场景 | 属性 | 内容要求 |
| --- | --- | --- |
| 根回合 / Agent | `gen_ai.input.messages` / `gen_ai.output.messages` | 本轮用户输入、最终 assistant 输出；根 span 必须单独携带，不能指望 Bridge 从子节点拼装 |
| 每次模型请求 | 同上 | 实际发给模型的 system、user、历史 assistant、tool 消息，以及本次真实 assistant 输出 / tool call |
| 模型信息 | `gen_ai.request.model` / `gen_ai.response.model` | 实际请求 / 返回模型；未知不伪造 |
| 工具执行 | `gen_ai.tool.name` / `gen_ai.tool.call.id` | 工具名与 provider 的调用 ID（如有），用于关联调用消息和结果 |
| 工具执行 | `gen_ai.tool.call.arguments` / `gen_ai.tool.call.result` | JSON 序列化的真实参数 / 成功结果；失败使用错误状态，不制造成功结果 |

内容格式沿用 SDK 中立契约的 [OTel GenAI v1.41.0](https://github.com/open-telemetry/semantic-conventions/tree/v1.41.0/docs/gen-ai)。本版本约定消息数组先序列化为 JSON 字符串，再放进 OTLP 属性的 `stringValue`，不是直接把业务数组塞入 `attributes`。工具参数、结果也放入 `stringValue`；合法对象保持对象语义，纯文本序列化为 JSON 字符串。

例如，下列展示的是 `gen_ai.input.messages` 的解码后内容：

```json
[
  {"role":"system","parts":[{"type":"text","content":"你是联调测试助手。"}]},
  {"role":"user","parts":[{"type":"text","content":"请将 hello 转成大写。"}]},
  {"role":"assistant","parts":[{"type":"tool_call","id":"call-1","name":"uppercase","arguments":{"text":"hello"}}]},
  {"role":"tool","parts":[{"type":"tool_call_response","id":"call-1","response":{"text":"HELLO"}}]}
]
```

对应输出为：

```json
[{"role":"assistant","parts":[{"type":"text","content":"HELLO"}],"finish_reason":"stop"}]
```

上面的 `stop` 表示样例已知结束原因；真实调用未知时填 `unknown`，不要猜测。输入 / 输出分别遵循官方 [input schema](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-input-messages.json) / [output schema](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-output-messages.json)。不把调试摘要或拼接预览冒充完整模型消息。

“全量内容”指双方约定采集范围内的真实数据，不包含密钥、HTTP Authorization、不可获得的模型内部信息。用户信息首先指身份与会话关联，不代表上传整份用户档案。内容关闭、脱敏、截断或丢弃由采集 owner 执行并记录内容无关的诊断；超限策略须显式约定，不能静默当作完整采集。当前 SDK sample 的预览与长度限制需由 SDK owner 单独评估，不能用本样例证明其已满足全量目标。

### 5.2 Token 口径：本次接入的必要前置

| Span | `suunto.usage.scope` | `gen_ai.usage.*` 的意义 |
| --- | --- | --- |
| 每次模型请求 | `provider_request` | 本次请求的 input / output tokens，作为统计依据 |
| 整轮根节点 | `turn_total` | 可选汇总，仅用于审计；Bridge 移入 metadata 后移除标准用量字段 |
| 独立模型工作，如记忆提取 | 非 `turn_total` | 保留该次实际模型调用用量；同一次请求不得在多个 span 重复计数 |

字段为整数：`gen_ai.usage.input_tokens`、`gen_ai.usage.output_tokens`，缓存命中量如实际可得则使用 `gen_ai.usage.cache_read.input_tokens`；不要再把缓存命中量加到总输入上。缺失用量应省略；估算要明确来源，不能当作 provider 实测值。

**当前 Collector 配置的 R4 已启用。** 接入方必须先提供请求级 span 和用量，再发送 `turn_total` 汇总；SDK 中对应能力是 `ProviderRequestTraceBridge`，其他实现只需满足同等数据契约。若当前只有根节点汇总，需先由 Bridge owner 调整 R4 策略并另行验收，不能直接接入当前配置，也不能去掉标记来逃避去重。同一管道混用不同口径须先达成一致。

合成样例含两次请求：`30/6` 与 `40/8`，整轮 `70/14`。经 R4 后标准用量合计应为 **84 tokens**，不是 168。样例模型与数字均为联调构造，不用于计费；真实成本取决于目标 Langfuse 的模型定价配置。

## 6. 发送、响应和失败处理

采集与导出应异步，不能阻塞用户主流程。客户端 owner 负责批量、有界队列、超时、重试、切后台 / 关闭时的有界 flush，以及错误和丢弃计数。建议首次联调使用小批次，单请求控制在 1 MiB 内；这是启动建议，不是已交付服务限额。最终按接入参数调整。

| 结果 | 客户端行为 |
| --- | --- |
| HTTP 200，完整成功 | 按请求编码解析 `ExportTraceServiceResponse`；JSON 可为 `{}` 或含空 `partialSuccess`，protobuf 可为零字节或等价空消息 |
| HTTP 200，`partialSuccess` 含拒收 / 警告 | 检查 `rejectedSpans`；记录拒收 / 警告计数，不重发整批 |
| 429、502、503、504，或可恢复网络失败 | 使用有界指数退避与抖动，遵守 `Retry-After`；重试保持同一批 ID 和内容 |
| 400、401、403、404、413、415 等其他 4xx / 5xx | 不原样循环重试；分别修复格式、凭据、路径或批次大小。401 按已约定流程刷新凭据 |

上表遵循 [OTLP HTTP 失败处理](https://opentelemetry.io/docs/specs/otlp/#failures-1)；不能把所有 5xx 都当作可重试。网关异常也可能返回非 OTLP 响应，客户端应保留状态码、错误分类和计数，不打印原始请求 / 响应内容。

`partialSuccess` 示例：

```json
{"partialSuccess":{"rejectedSpans":"2","errorMessage":"invalid spans"}}
```

完整 HTTP 成功只代表本次接收成功，不能证明 Langfuse 已落库或可查询。Bridge 当前使用内存队列，存在进程退出、队列满、重试耗尽等丢失条件；本契约提供尽力送达，不承诺零丢失或 exactly-once。客户端重试也可能产生重复，Bridge 不做业务去重。网络重试保留 ID，新执行必须新建 ID。

客户端按账号 / 区域绑定队列；切换账号时不能把旧数据用新账号凭据或发往另一区域。内容、鉴权失败及队列溢出都不得触发跨区回退。

## 7. 可运行联调样例

附件 [make_trace.py](examples/make_trace.py) 只生成合成数据，不调用模型、不读用户数据、不自动上传。Python 3 标准库即可运行；每次生成新 ID 和最近的时间戳。SDK/App owner 可以用生成的 JSON 对照自己 exporter 的数据。

在仓库根目录运行：

```bash
python3 docs/examples/make_trace.py > /tmp/owner-trace.json
```

trace ID 会输出到 stderr；JSON 包含 1 个根、1 个 Agent、2 个模型请求、1 个工具执行，共 5 个 span。取得真实 Bridge URL 与入口凭据后，在 Bash 中发送：

```bash
export BRIDGE_TRACES_URL='https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces'
export BRIDGE_AUTH_HEADER='STTAuthorization'
# BRIDGE_AUTH_VALUE 通过受控方式注入当前环境，不把真实值写进文档或脚本。

curl --silent --show-error --max-time 30 \
  --request POST "${BRIDGE_TRACES_URL:?请设置真实入口}" \
  --header 'Content-Type: application/json' \
  --header "${BRIDGE_AUTH_HEADER:?}:${BRIDGE_AUTH_VALUE:?请注入入口凭据}" \
  --data-binary @/tmp/owner-trace.json \
  --output /tmp/owner-trace-response.json \
  --write-out 'HTTP %{http_code}\n'
```

不要仅凭 curl 的退出码判定成功：还需检查 HTTP 状态与 OTLP 响应。该命令不自动重试。测试新 trace 时重新生成文件；故障重试测试则保留原文件。仅限本机且未启用鉴权的 Collector 联调时，可以用 loopback HTTP 地址并省略鉴权头。

protobuf 接入方用自己的 OTLP exporter 发出等价数据，不将 JSON 文本标成 protobuf。仓库的 `make_trace.py` 只生成 JSON；protobuf 联调需由实际 exporter 发送并单独验收。

## 8. 联合验收与交付证据

2026-12-02 服务端验收：新域名合成 JSON trace `0a848a93d9a644b7bf801f8e2cb84abe` 返回 HTTP 200、`{"partialSuccess":{}}`，Langfuse 查询得到 5 个 observation、84 tokens。缺失 / 无效凭据均返回 401。以下为完整联合验收标准，尚不表示真实客户端或所有场景已通过。

| 验收项 | 通过标准 |
| --- | --- |
| 公网入口 | iOS / Android 从非公司内网通过受信任 HTTPS 成功上报；缺失 / 错误凭据被拒绝 |
| 双编码 | JSON、protobuf 均通过；数据含义一致 |
| 真实场景 | 各 owner 的实际构建分别执行含工具调用的一轮；无新增重复埋点，记录组件版本与 trace ID |
| 身份与层级 | 按 trace ID 可定位，父子关系正确，用户、会话、来源可区分；多轮可按 session 聚合 |
| 消息与工具 | 根节点输入 / 最终输出、每次模型请求的消息、工具参数与结果逐项对照原执行 |
| 用量 | 请求级计数正确，整轮不重复；样例合计 84，实际场景对照 provider 返回值 |
| 失败 / 取消 | 状态与分类正确，不伪造成功内容；401、限流、断网、队列满等行为有证据 |
| 切换与关闭 | 账号 / 区域切换不串数据；前后台切换与关闭不阻塞业务，丢弃可计数 |
| 运行与维护 | Bridge 收取 / 导出 / 失败计数可核对；Langfuse 可查；Langfuse 密钥不进入客户端，内容和凭据不进入运行日志 |

Langfuse 的列表 Input/Output、根 observation 内容、子 generation 内容分别核对。不能以“列表为空”直接推断未收到 trace，也不能以“有 trace”证明消息完整。不同版本展示与字段映射存在差异，Bridge owner 负责适配；当前 API 的展示兼容会为 `parts` 消息补充 `langfuse.observation.input/output`，具体规则见下节；部署前线上仍使用旧版本。客户端继续遵守本文中立字段，不为页面差异新增厂商字段。参考 [Langfuse OTLP 接入说明](https://langfuse.com/integrations/native/opentelemetry)。

owner 交付结果至少包含：组件与 exporter 版本、service.name、编码方式、场景、trace ID、HTTP / partial-success 结果、内容与用量核对结果、未覆盖项。文档样例通过只是协议联调证据，真实设备与目标 Langfuse 通过后才是端到端验收。


## 9. Langfuse 列表展示兼容

Langfuse 3.150.0 的列表 `compact` 接口只提取消息顶层 `content`，对仅有 `role + parts` 的标准消息可能返回空，完整详情仍有内容。Bridge API 在鉴权及请求体检查后添加派生的 `langfuse.observation.input/output`，不要求客户端发送厂商字段，也不修改原始 `gen_ai.input.messages` / `gen_ai.output.messages`。

- 纯文本 parts 按顺序连接为 `content`，原有 role、parts、finish_reason 等字段完整保留。
- 包含工具调用、图片或未知 part 时，`content` 使用完整 parts 的 JSON 字符串，便于列表查看；不丢弃结构化内容。
- 已有消息 `content` 或已有 Langfuse input/output 属性时优先保留；没有消息、空 parts 或无法解析的消息不会生成内容。
- JSON 与 protobuf 均支持；protobuf 使用官方生成的数据类型，保留未知字段。未发生适配的请求按原字节转发。原始与适配后请求体均受同一大小上限约束，超限返回 413。

该功能需发布包含此改动的 API 镜像后生效，只影响新上报的数据，不回填历史 trace。已有内容的历史记录仍可在详情查看；本来未上报消息的记录不会自动产生输入输出。生产入口、鉴权和 Collector 导出方式保持现有配置。

### 2026-12-02 发布前验证

本地新展示转换函数 → 临时 Collector → 现有 Langfuse 3.150.0 的实际写入验证通过：

| 编码 | trace ID | compact Input / Output |
| --- | --- | --- |
| JSON | `a4a64e4ab1fa4f7d99f1af92db4e45ec` | `请将 hello 转成大写。` / `HELLO` |
| protobuf | `53ab3e794e7d427b9aa6c37a15222e2c` | `请将 hello 转成大写。` / `HELLO` |

两条均包含 5 个 observation、84 tokens，原始 parts 与工具结构保留。86 项本地测试、Ruff、API / Collector 镜像构建和无网络配置 / 装配检查通过。此次验证未替换线上 Bridge，也未经过公网入口或真实云鉴权；新版本上线后仍需验证完整公网链路。临时 Collector 与 SSH 隧道已清理。
