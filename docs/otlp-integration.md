# Langfuse 一期观测需求与上报接入规范

| 项目 | 约定 |
| --- | --- |
| 适用对象 | SDK、APP 和 Bridge 开发者 |
| 接入阶段 | 一期 |
| 上报协议 | OTLP/HTTP Traces |
| 支持编码 | **JSON 或 Protobuf，各端任选一种** |
| 更新日期 | 2026-12-16 |

[观测需求](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#2-一期观测需求) · [调用链示例](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#3-调用链示例) · [上报接口](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#4-上报接口) · [字段规范](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#5-字段规范) · [JSON 示例](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#6-json-示例) · [联调与验收](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#7-联调与验收) · [参考规范](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#8-参考规范)

## 1. 观测目标

**在 Langfuse 打开一条记录，就能看清 Agent 如何借助模型和工具完成一轮问答。**

一轮从 **SDK 收到用户问题** 开始，到 **Agent 生成最终答案**、执行失败或取消时结束。APP 页面渲染和回复后的独立后台任务不计入本轮耗时。

SDK/APP 负责采集并上报实际执行过程。Bridge 负责接收数据、适配展示字段并转发至 Langfuse。接入方只需上报本规范约定的 OpenTelemetry 标准字段。

## 2. 一期观测需求

### 2.1 观测内容

| 观测维度 | 在 Langfuse 中要看清什么 | 上游需要采集什么 |
| --- | --- | --- |
| 用户问答 | 用户问了什么，Agent 最终如何回答？ | 本轮问题、最终回复和执行状态 |
| 模型调用 | 每次模型收到了什么，返回了什么？ | 提供方、模型名、实际输入消息和输出内容，含工具调用指令 |
| 工具调用 | 哪些工具实际执行了，结果如何？ | 工具名、可获取的调用 ID、参数、结果和执行状态 |
| 调用链路 | 各步骤如何关联？本轮属于哪个会话？ | 本轮和各步骤的 ID、父子关系、会话 ID 和可获取的用户 ID |
| 执行耗时 | 整轮用了多久，哪个步骤最耗时？ | 整轮及各步骤的起止时间 |
| Token 用量 | 每次模型调用消耗了多少 Token？ | 仅在模型调用节点记录提供方返回的输入和输出 Token 数 |

### 2.2 采集范围

- **必须支持正文采集开关。** 开启后可核对问题、回复、模型消息、工具参数和结果。关闭后仍需保留调用关系、状态、时间和已知用量。具体规则见[正文采集与 Token 统计](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#58-正文采集与-token-统计)。
- **首响应时间可选。** 模型首个内容块、模型首段文本和服务端首段文本是不同事件。若采集，请分别说明计时起点、结束事件和单位。
- **后续范围**包括后台记忆写入、SQL 保存、MCP 服务发现和护栏服务的内部诊断，以及成功率、P95 等汇总报表。若这些功能影响本轮回答，仍需在相应的模型输入、工具结果或本轮状态中体现。

### 2.3 核心概念

| 术语 | 在本规范中的含义 |
| --- | --- |
| Trace（调用链） | 一轮问答的完整记录。同一会话的不同轮次使用不同的 Trace ID |
| Span（节点） | 有起止时间的一次操作，如一次模型请求或工具执行。根节点覆盖整轮 |
| Attribute（属性） | 描述资源或节点的键值对，如模型名称、输入 Token 数 |
| OpenTelemetry（OTel） | 定义观测数据模型和字段含义，并提供采集、处理和导出数据的工具 |
| OTLP | OpenTelemetry 的数据传输协议。本项目通过 HTTP POST 上报调用链 |
| JSON / Protobuf | 同一 OTLP 消息的两种编码。本文用 JSON 展示字段和示例 |

本文中的 **SDK** 指接收用户问题的业务 SDK。**OpenTelemetry SDK** 是开发者可选用的采集工具，其导出器（exporter）负责把记录编码并发送到上报接口。

## 3. 调用链示例

用户在 2026 年 12 月 16 日早上问「我昨晚睡得怎么样？」。下面用一组开启正文采集的合成数据，展示模型如何取得睡眠记录并作答。工具名、参数、时间和用量仅供联调。

```text
01  本轮问答 chat_turn（900 ms）
└── 02  Agent 执行 coach.run（890 ms）
    ├── 03  第一次模型调用（180 ms）
    │       根据用户问题，请求查询 2026-12-15 的睡眠记录
    ├── 04  工具执行 get_sleep_summary（90 ms）
    │       返回睡眠时长 452 分钟、睡眠评分 85 分
    └── 05  第二次模型调用（540 ms）
            结合工具结果生成最终答复
```

Agent 最终回答「你昨晚睡了 7 小时 32 分，睡眠评分为 85 分。」

图中编号对应[完整请求](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#63-完整问答过程)里 `spanId` 的末两位。核对这轮记录时，可以沿两条线索查看。

- **执行关系**由 `parentSpanId` 表示。03、04、05 都由 Agent 调度，父节点都是 02。整轮耗时取根节点的 900 ms，不能把父节点和子节点的耗时相加。
- **工具调用**由 `call-1` 串联。它出现在 03 的调用指令、04 的工具调用 ID 和 05 的输入消息中。对照 04 的输出与 05 的输入，就能确认模型实际收到了 452 分钟和 85 分。

## 4. 上报接口

### 4.1 请求地址与鉴权

| 项目 | 约定 |
| --- | --- |
| 请求方法 | `POST` |
| 联调地址 | `https://test-ai-telemetry-bridge.suunto-operations.cn/v1/traces` |
| 鉴权请求头 | `STTAuthorization`，原样填写当前有效业务凭据，不加 Bearer 前缀。凭据获取和刷新复用现有业务流程 |
| 请求压缩 | 当前接口仅接收未压缩的请求 |

核对客户端最终发出的请求路径为 `/v1/traces`。若客户端自动拼接路径，避免多出 `/otel` 前缀或重复追加 `/v1/traces`。凭据只放在鉴权头中，不写入观测字段或日志。

### 4.2 数据编码

两种编码共用同一地址、鉴权方式、字段含义和验收标准。每个请求只用一种编码，`Content-Type` 必须与请求体一致。

| 编码 | Content-Type | 请求体 |
| --- | --- | --- |
| JSON | `application/json` | `ExportTraceServiceRequest` 的 OTLP JSON 表示，见[第 6 节](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#6-json-示例) |
| Protobuf | `application/x-protobuf` | 同一消息的二进制序列化结果，可直接发送，无需先生成 JSON |

请求按资源、埋点组件和节点分组。即使只上报一个节点，也要保留 `resourceSpans → scopeSpans → spans` 三层结构。

可复用 OpenTelemetry SDK 和支持所选编码的 OTLP/HTTP 导出器，也可用现有 HTTP 客户端直接上报。

### 4.3 上报时机与调用关系

**最小上报单位是一个已结束的完整 Span。** 一个请求可以携带一个或多个节点，同一轮也可以分批发送。

| 操作 | 何时开始 | 何时结束 |
| --- | --- | --- |
| 本轮问答 | SDK 收到本轮问题 | Agent 生成最终答案、本轮失败或取消 |
| Agent 执行 | 进入独立的 Agent 执行步骤 | 该 Agent 完成、失败或取消 |
| 模型调用 | 发起一次实际可观测的模型请求 | 收到最终响应、失败或取消。流式响应在同一节点合并 |
| 工具调用 | 工具真正开始执行 | 返回业务结果、失败或取消 |

- **关联节点。** 同一轮共用 `traceId`，每个节点生成独立的 `spanId`。子节点将实际父节点的 `spanId` 写入自己的 `parentSpanId`。根节点省略该字段。
- **按实际执行采集。** 模型提出工具调用指令后，只有工具实际执行才创建工具节点。每次可观测的模型重试是一次新请求，使用新的节点 ID。
- **跨组件传递上下文。** SDK 向 Agent 传递当前调用链和父节点信息。跨进程时建议复用 W3C Trace Context。各组件只上报自己负责的节点。
- **允许子节点先到。** 节点开始时即可确定 ID，结束后即可入队。无需等待整轮完成。上报后不要用同一 ID 反复发送修改版来追加流式片段或用量。

Agent 在远端执行时，双方需核对答案生成的结束信号、时间来源及两端时钟。若只能测到 SDK 收到最终回复的时间，请在验收记录中说明与目标计时范围的差异。

### 4.4 响应与失败处理

**收到 HTTP 200 后仍需检查是否有节点被拒收。** 按响应的 `Content-Type` 解析 `ExportTraceServiceResponse`。联调时还需按 `traceId` 在 Langfuse 核对实际记录。

| 结果 | 接入端处理 |
| --- | --- |
| HTTP 200，完整接收 | JSON 可返回 `{}` 或 `{"partialSuccess":{}}`。Protobuf 可返回零字节或含空 `partial_success` 的消息 |
| HTTP 200，部分接收或告警 | 检查 `partialSuccess` 中的 `rejectedSpans` 和 `errorMessage`，记录拒收或告警计数，不重发整批。见[响应示例](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#64-响应示例) |
| 可恢复网络故障，或 429、502、503、504 | 限制重试次数或总时长，采用指数退避和随机抖动，遵守 `Retry-After`。网络重试保留原 ID 和内容，可能重复送达 |
| 401 | 按已有业务流程刷新凭据，避免反复发送无效凭据 |
| 413 | 减小批次。若单个节点过大，按约定限制正文长度并标记截断 |
| 400、403、404、415 等其他失败 | 检查请求格式、权限、地址、编码和压缩设置，修正后再发送 |

上报**必须**与问答主流程异步执行。设置队列容量和请求超时，按账号和目标区域隔离队列。切换账号后，不能用新账号凭据发送旧账号数据。导出失败、超时和队列丢弃应可计数，诊断信息不记录请求或响应原文。

**建议**按时间或数量批量发送，每批小于 1 MiB 并保留余量。切后台或退出时，在限定时间内尝试发送剩余数据。

## 5. 字段规范

一期仅使用 OTLP 标准结构和 OpenTelemetry 官方语义属性。所有节点都按第 5.1、5.2 和 5.7 节记录通用信息、用户与会话、执行状态。再按节点类型查阅第 5.3 至 5.6 节，填写对应的 `gen_ai.*` 属性。

| 上报要求 | 含义 |
| --- | --- |
| 必须 | 所有适用的节点都要填写，验收时逐项核对 |
| 条件必填 | 满足该行说明的条件时必须填写 |
| 建议 | 推荐做法，不单独作为验收条件 |
| 可选 | 接入方按需提供 |

[通用字段](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#51-通用字段) · [用户与会话](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#52-用户与会话字段) · [根节点](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#53-根节点字段) · [Agent](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#54-agent-节点字段) · [模型](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#55-模型调用节点字段) · [工具](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#56-工具调用节点字段) · [执行状态](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#57-执行状态与异常处理) · [正文与用量](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#58-正文采集与-token-统计)

### 5.1 通用字段

Resource 标识实际执行组件，Scope 标识产生这些记录的埋点组件。两者随各自分组携带，组内的每个 Span 表示一步操作。

| 位置 | 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- | --- |
| Resource 属性 | `service.name` | string | 必须 | 执行组件名称，如 `suunto-ai-sdk` |
| Resource 属性 | `service.version` | string | 必须 | 执行组件版本 |
| Scope | `name` | string | 必须 | 埋点组件名称，如 `suunto.ai.agent` |
| Scope | `version` | string | 必须 | 埋点组件版本 |
| Span | `traceId` | 16 字节 | 必须 | 同一轮共用。JSON 为 32 位十六进制字符串 |
| Span | `spanId` | 8 字节 | 必须 | 标识当前节点。JSON 为 16 位十六进制字符串 |
| Span | `parentSpanId` | 8 字节 | 条件必填 | 子节点填父节点的 `spanId`，根节点省略 |
| Span | `name` | string | 必须 | 本次操作的名称，如 `chat_turn`、`chat example-model` |
| Span | `kind` | enum | 必须 | 按实际操作填写。示例中内部操作为 `1`，远端模型调用为 `3` |
| Span | `startTimeUnixNano` | uint64 | 必须 | 当前节点开始时刻，Unix 纳秒 |
| Span | `endTimeUnixNano` | uint64 | 必须 | 当前节点结束时刻，Unix 纳秒 |

ID 不能全零。Protobuf 使用原始字节表示 ID。JSON 中枚举用数字，纳秒时间戳用十进制字符串。

表中类型表示属性的实际值类型。JSON 请求中，字符串属性写入 `value.stringValue`，整数属性写入 `value.intValue` 并用十进制字符串表示。例如输入 30 Token 对应 `{"key":"gen_ai.usage.input_tokens","value":{"intValue":"30"}}`。

### 5.2 用户与会话字段

这些属性放在每个 Span 的 `attributes` 中。同一轮保持用户和会话一致。同一会话的新一轮复用会话 ID，生成新的 `traceId`。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `user.id` | string | 条件必填 | 有用户上下文时填写不透明的业务 ID，避免使用手机号等直接身份信息 |
| `session.id` | string | 条件必填 | 对话场景填写会话 ID，同一会话跨轮复用 |
| `gen_ai.conversation.id` | string | 条件必填 | 对话场景与 `session.id` 取相同值 |

### 5.3 根节点字段

根节点记录用户这次问了什么、Agent 最终答了什么。示例中根节点名为 `chat_turn`，不附带模型调用历史或整轮 Token 汇总。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `gen_ai.operation.name` | string | 必须 | 本例用 `invoke_workflow` 表示整轮问答 |
| `gen_ai.input.messages` | string | 条件必填 | 正文开启时记录本轮用户问题 |
| `gen_ai.output.messages` | string | 条件必填 | 正文开启且生成最终答复时记录实际答复。失败或取消时不补写答案 |

### 5.4 Agent 节点字段

有独立 Agent 执行步骤时创建此节点。子 Agent 按实际调用关系建立下级节点。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `gen_ai.operation.name` | string | 必须 | 调用 Agent 使用 `invoke_agent`。示例沿用已有 SDK 的 `coach.run` 节点及 `invoke_workflow` 操作 |
| `gen_ai.provider.name` | string | 条件必填 | 使用 `invoke_agent` 时按 GenAI 规范填写 Agent 提供方 |
| `gen_ai.input.messages` | string | 条件必填 | 正文开启时记录该 Agent 实际收到的消息 |
| `gen_ai.output.messages` | string | 条件必填 | 正文开启且有输出时记录该 Agent 的实际输出 |

### 5.5 模型调用节点字段

每次模型请求单独记录。在睡眠查询示例中，第一次调用输出工具指令，第二次调用的输入还包含前次指令和工具结果。开启正文采集时，两次请求分别保留各自的消息。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `gen_ai.operation.name` | string | 必须 | 取真实操作名，示例中的对话调用为 `chat` |
| `gen_ai.provider.name` | string | 必须 | 模型提供方，示例中的 `openai` 为合成值 |
| `gen_ai.request.model` | string | 条件必填 | 已知请求模型时填写 |
| `gen_ai.response.model` | string | 条件必填 | 提供方返回模型名称时按实际值填写 |
| `gen_ai.input.messages` | string | 条件必填 | 正文开启时，按发送顺序记录实际消息，含适用的系统指令、用户问题、历史回复和工具结果 |
| `gen_ai.output.messages` | string | 条件必填 | 正文开启且有输出时记录实际文本或工具调用指令 |
| `gen_ai.usage.input_tokens` | int | 条件必填 | 提供方返回时填写本次请求的最终输入 Token 数 |
| `gen_ai.usage.output_tokens` | int | 条件必填 | 提供方返回时填写本次请求的最终输出 Token 数 |
| `gen_ai.usage.cache_read.input_tokens` | int | 可选 | 缓存命中的输入 Token 数，已包含在输入总量中 |

### 5.6 工具调用节点字段

每次实际执行产生一个节点。示例中的 `get_sleep_summary` 代表联调用的睡眠查询工具，实际接入使用真实工具名和参数。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `gen_ai.operation.name` | string | 必须 | 填写 `execute_tool` |
| `gen_ai.tool.name` | string | 必须 | 实际执行的工具名 |
| `gen_ai.tool.call.id` | string | 条件必填 | 可获取时填写模型指令中的调用 ID，如 `call-1`。它与 `spanId` 的用途不同 |
| `gen_ai.tool.call.arguments` | string | 条件必填 | 正文开启时记录实际执行参数，如查询日期 |
| `gen_ai.tool.call.result` | string | 条件必填 | 正文开启且有业务结果时按原样记录，包括正常的空结果 |

### 5.7 执行状态与异常处理

每个节点记录自身结果。工具正常返回空数据与工具执行失败要能区分。若工具失败后 Agent 成功恢复并完成回答，工具节点保留失败状态，根节点按最终结果记录成功。

| 字段 | 类型 | 上报要求 | 说明 |
| --- | --- | --- | --- |
| `status.code` | enum | 条件必填 | 失败或取消时必须填 `2`。正常结束可用 `0`（默认，未设置）或 `1`（成功） |
| `error.type` | string | 条件必填 | 失败时在 `attributes` 中记录错误类别，如 `timeout`。本项目约定取消时填 `cancelled`，不附带正文 |

### 5.8 正文采集与 Token 统计

**正文开关控制四个属性。** 关闭时省略 `gen_ai.input.messages`、`gen_ai.output.messages`、`gen_ai.tool.call.arguments`、`gen_ai.tool.call.result`。保留模型名、工具名、可获取的调用 ID、调用关系、状态、时间和已知用量。

开启时先脱敏、限长，再把消息数组、工具参数和工具结果分别序列化为 JSON 字符串，写入 OTLP 字符串属性。此规则同时适用于 JSON 和 Protobuf 请求。消息使用 `role` 和 `parts`。输出消息的 `finish_reason` 取实际值，未知时填 `unknown`。

正文只记录实际可见的输入、输出与工具调用，排除凭据和模型内部推理信息。内容关闭、过滤、截断或丢弃时保留不含原文的诊断信息。正式环境的内容范围、脱敏规则、采样和长度限制由双方确认。

**只有模型调用节点上报 Token。** 根节点、Agent 和工具节点均不填写 `gen_ai.usage.*`。每次请求只取提供方返回的最终用量。流式响应不累加中间片段的累计值。未返回的项省略，实际返回零才填零。

核对整轮用量时，将各模型节点的已知输入和输出分别求和。缓存命中量不重复累加，整轮合计也不再上报。

## 6. JSON 示例

[消息结构](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#61-消息结构) · [单个模型调用](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#62-单个模型调用) · [完整问答过程](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#63-完整问答过程) · [响应示例](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#64-响应示例)

### 6.1 消息结构

以根节点的用户问题为例，先看序列化前的消息数组。

```json
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "我昨晚睡得怎么样？"
      }
    ]
  }
]
```

写入 `gen_ai.input.messages` 后，数组变成一个字符串。下方是 `attributes` 中的一项。请使用 JSON 库处理转义。

```json
{
  "key": "gen_ai.input.messages",
  "value": {
    "stringValue": "[{\"role\":\"user\",\"parts\":[{\"type\":\"text\",\"content\":\"我昨晚睡得怎么样？\"}]}]"
  }
}
```

下面是第 2 次模型调用实际接收的四条消息，按发送顺序展开。后两条分别是模型发出的工具指令和工具返回的结果，两者的 `id` 均为 `call-1`。

```json
[
  {
    "role": "system",
    "parts": [{"type": "text", "content": "今天是 2026-12-16。请根据睡眠记录回答。"}]
  },
  {
    "role": "user",
    "parts": [{"type": "text", "content": "我昨晚睡得怎么样？"}]
  },
  {
    "role": "assistant",
    "parts": [
      {
        "type": "tool_call",
        "id": "call-1",
        "name": "get_sleep_summary",
        "arguments": {"date": "2026-12-15"}
      }
    ]
  },
  {
    "role": "tool",
    "parts": [
      {
        "type": "tool_call_response",
        "id": "call-1",
        "response": {"duration_minutes": 452, "score": 85}
      }
    ]
  }
]
```

### 6.2 单个模型调用

这是睡眠查询中第一次模型调用（03）结束后发送的完整请求体。此例关闭正文采集，保留模型信息、状态、时间和用量。父节点（02）尚未上报，子节点仍填写 `parentSpanId`。

```json
{
  "resourceSpans": [
    {
      "resource": {
        "attributes": [
          {"key": "service.name", "value": {"stringValue": "suunto-ai-sdk"}},
          {"key": "service.version", "value": {"stringValue": "1.0"}}
        ]
      },
      "scopeSpans": [
        {
          "scope": {"name": "suunto.ai.agent", "version": "1.0"},
          "spans": [
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000003",
              "name": "chat example-model",
              "kind": 3,
              "startTimeUnixNano": "1797379200020000000",
              "endTimeUnixNano": "1797379200200000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                {"key": "gen_ai.provider.name", "value": {"stringValue": "openai"}},
                {"key": "gen_ai.request.model", "value": {"stringValue": "example-model"}},
                {"key": "gen_ai.response.model", "value": {"stringValue": "example-model"}},
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "30"}},
                {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "6"}}
              ],
              "status": {"code": 1},
              "parentSpanId": "0000000000000002"
            }
          ]
        }
      ]
    }
  ]
}
```

### 6.3 完整问答过程

本例开启正文采集，将[调用链中的五个节点](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#3-调用链示例)放在一个请求里，方便逐项比对。实际发送时可以分批。

| 节点 | 输入 Token | 输出 Token | 可核对的结果 |
| --- | ---: | ---: | --- |
| 01 本轮问答 | — | — | 用户问题和最终答复 |
| 02 Agent 执行 | — | — | 03、04、05 的父节点 |
| 03 第一次模型调用 | 30 | 6 | 发出 `call-1`，指定查询日期 |
| 04 睡眠查询工具 | — | — | 返回 `duration_minutes = 452` 和 `score = 85` |
| 05 第二次模型调用 | 40 | 8 | 收到工具结果，回答睡眠时长和评分 |

两次调用合计输入 70、输出 14，共 **84 Token**。这些数字只用于核对样例。真实请求按提供方返回值验收。

**第 6.2 节和本节是两种独立的演示。** 为方便对照，它们复用了固定 ID，不能先后作为新记录发送。实际联调时请生成新 ID 并使用真实起止时间。

<details>
<summary>展开完整 OTLP JSON 请求体（5 个节点）</summary>

```json
{
  "resourceSpans": [
    {
      "resource": {
        "attributes": [
          {"key": "service.name", "value": {"stringValue": "suunto-ai-sdk"}},
          {"key": "service.version", "value": {"stringValue": "1.0"}}
        ]
      },
      "scopeSpans": [
        {
          "scope": {"name": "suunto.ai.agent", "version": "1.0"},
          "spans": [
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000001",
              "name": "chat_turn",
              "kind": 1,
              "startTimeUnixNano": "1797379200000000000",
              "endTimeUnixNano": "1797379200900000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "invoke_workflow"}},
                {
                  "key": "gen_ai.input.messages",
                  "value": {"stringValue": "[{\"role\":\"user\",\"parts\":[{\"type\":\"text\",\"content\":\"我昨晚睡得怎么样？\"}]}]"}
                },
                {
                  "key": "gen_ai.output.messages",
                  "value": {"stringValue": "[{\"role\":\"assistant\",\"parts\":[{\"type\":\"text\",\"content\":\"你昨晚睡了 7 小时 32 分，睡眠评分为 85 分。\"}],\"finish_reason\":\"stop\"}]"}
                }
              ],
              "status": {"code": 1}
            },
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000002",
              "name": "coach.run",
              "kind": 1,
              "startTimeUnixNano": "1797379200010000000",
              "endTimeUnixNano": "1797379200900000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "invoke_workflow"}},
                {
                  "key": "gen_ai.input.messages",
                  "value": {"stringValue": "[{\"role\":\"user\",\"parts\":[{\"type\":\"text\",\"content\":\"我昨晚睡得怎么样？\"}]}]"}
                },
                {
                  "key": "gen_ai.output.messages",
                  "value": {"stringValue": "[{\"role\":\"assistant\",\"parts\":[{\"type\":\"text\",\"content\":\"你昨晚睡了 7 小时 32 分，睡眠评分为 85 分。\"}],\"finish_reason\":\"stop\"}]"}
                }
              ],
              "status": {"code": 1},
              "parentSpanId": "0000000000000001"
            },
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000003",
              "name": "chat example-model",
              "kind": 3,
              "startTimeUnixNano": "1797379200020000000",
              "endTimeUnixNano": "1797379200200000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                {"key": "gen_ai.provider.name", "value": {"stringValue": "openai"}},
                {"key": "gen_ai.request.model", "value": {"stringValue": "example-model"}},
                {"key": "gen_ai.response.model", "value": {"stringValue": "example-model"}},
                {
                  "key": "gen_ai.input.messages",
                  "value": {"stringValue": "[{\"role\":\"system\",\"parts\":[{\"type\":\"text\",\"content\":\"今天是 2026-12-16。请根据睡眠记录回答。\"}]},{\"role\":\"user\",\"parts\":[{\"type\":\"text\",\"content\":\"我昨晚睡得怎么样？\"}]}]"}
                },
                {
                  "key": "gen_ai.output.messages",
                  "value": {"stringValue": "[{\"role\":\"assistant\",\"parts\":[{\"type\":\"tool_call\",\"id\":\"call-1\",\"name\":\"get_sleep_summary\",\"arguments\":{\"date\":\"2026-12-15\"}}],\"finish_reason\":\"tool_calls\"}]"}
                },
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "30"}},
                {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "6"}}
              ],
              "status": {"code": 1},
              "parentSpanId": "0000000000000002"
            },
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000004",
              "name": "get_sleep_summary",
              "kind": 1,
              "startTimeUnixNano": "1797379200210000000",
              "endTimeUnixNano": "1797379200300000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "execute_tool"}},
                {"key": "gen_ai.tool.name", "value": {"stringValue": "get_sleep_summary"}},
                {"key": "gen_ai.tool.call.id", "value": {"stringValue": "call-1"}},
                {"key": "gen_ai.tool.call.arguments", "value": {"stringValue": "{\"date\":\"2026-12-15\"}"}},
                {"key": "gen_ai.tool.call.result", "value": {"stringValue": "{\"duration_minutes\":452,\"score\":85}"}}
              ],
              "status": {"code": 1},
              "parentSpanId": "0000000000000002"
            },
            {
              "traceId": "0123456789abcdef0123456789abcdef",
              "spanId": "0000000000000005",
              "name": "chat example-model",
              "kind": 3,
              "startTimeUnixNano": "1797379200310000000",
              "endTimeUnixNano": "1797379200850000000",
              "attributes": [
                {"key": "user.id", "value": {"stringValue": "synthetic-owner-test"}},
                {"key": "session.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.conversation.id", "value": {"stringValue": "demo-sleep-session-01"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                {"key": "gen_ai.provider.name", "value": {"stringValue": "openai"}},
                {"key": "gen_ai.request.model", "value": {"stringValue": "example-model"}},
                {"key": "gen_ai.response.model", "value": {"stringValue": "example-model"}},
                {
                  "key": "gen_ai.input.messages",
                  "value": {"stringValue": "[{\"role\":\"system\",\"parts\":[{\"type\":\"text\",\"content\":\"今天是 2026-12-16。请根据睡眠记录回答。\"}]},{\"role\":\"user\",\"parts\":[{\"type\":\"text\",\"content\":\"我昨晚睡得怎么样？\"}]},{\"role\":\"assistant\",\"parts\":[{\"type\":\"tool_call\",\"id\":\"call-1\",\"name\":\"get_sleep_summary\",\"arguments\":{\"date\":\"2026-12-15\"}}]},{\"role\":\"tool\",\"parts\":[{\"type\":\"tool_call_response\",\"id\":\"call-1\",\"response\":{\"duration_minutes\":452,\"score\":85}}]}]"}
                },
                {
                  "key": "gen_ai.output.messages",
                  "value": {"stringValue": "[{\"role\":\"assistant\",\"parts\":[{\"type\":\"text\",\"content\":\"你昨晚睡了 7 小时 32 分，睡眠评分为 85 分。\"}],\"finish_reason\":\"stop\"}]"}
                },
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "40"}},
                {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "8"}}
              ],
              "status": {"code": 1},
              "parentSpanId": "0000000000000002"
            }
          ]
        }
      ]
    }
  ]
}
```

</details>

也可在仓库根目录运行以下命令生成带新 ID 和近期时间戳的睡眠查询样例。脚本仅生成 JSON，不发送请求。

```bash
python3 docs/examples/make_trace.py > /tmp/agent-trace.json
```

### 6.4 响应示例

完整接收时，HTTP 200 的 JSON 响应可以是空对象。

```json
{}
```

下例同样返回 HTTP 200，但本批有 2 个节点被拒收。接入端应记录拒收数量，避免整批重发。若拒收数为 0 且有错误消息，则按告警记录。

```json
{
  "partialSuccess": {
    "rejectedSpans": "2",
    "errorMessage": "invalid spans"
  }
}
```

## 7. 联调与验收

### 7.1 睡眠查询验收

1. 在真实设备上运行待验收版本的 SDK/APP，连接联调环境，开启正文采集。各端用实际选定的一种编码验收。
2. 准备一条合成睡眠记录，提问「我昨晚睡得怎么样？」。通过实际 Agent 执行一次包含模型调用、工具查询和后续模型回答的问答。
3. 检查 HTTP 状态和部分接收结果。用本轮 `traceId` 打开 Langfuse 记录，对照执行时实际发送和收到的数据，逐项核验下表。

| 观测维度 | 通过条件 |
| --- | --- |
| 用户问答 | 根节点输入与 SDK 收到的问题一致，输出与 Agent 最终答复一致，执行状态正确 |
| 模型调用 | 每次模型请求均可单独查看。模型信息、实际输入和输出逐次对应，能从后续请求确认模型收到了哪些睡眠数据 |
| 工具调用 | 能核对实际查询日期、工具结果和状态。调用 ID 可得时，模型指令、工具节点和结果消息中的 ID 一致 |
| 调用链路 | 同一轮归入一条 Trace，节点数量和父子关系与实际执行一致，用户、会话和来源组件正确 |
| 执行耗时 | 根节点和各步骤的起止时间与实际记录一致。整轮耗时从 SDK 收到问题算到 Agent 生成最终答案 |
| Token 用量 | 只有模型节点携带用量，逐次与提供方返回值一致。缺失项省略，整轮没有重复计数 |

[完整 JSON 样例](https://github.com/moshinian/langfuse-otlp-bridge/blob/develop/docs/otlp-integration.md#63-完整问答过程)用于检查字段、层级和计数。真实设备验收以实际执行为准，不要求固定为五个节点、84 Token 或逐字复现示例答复。

### 7.2 接入与异常场景

| 场景 | 通过条件 |
| --- | --- |
| 请求与鉴权 | HTTPS 请求路径为 `/v1/traces`，请求体与 `Content-Type` 一致，客户端正确解析响应。缺失或无效凭据被拒绝 |
| 分批上报，子节点先到 | 使用一轮新数据，先发模型和工具节点。确认可按 `traceId` 查询后，再发 Agent 和根节点。每个节点只发一次，重新查询能还原完整调用树，用量一致 |
| 同一会话再次提问 | 复用会话 ID，生成新的 `traceId`，两轮问答独立可查 |
| 未调用工具或用量缺失 | 未执行的工具不生成节点。未返回的 Token 数不补零 |
| 关闭正文采集 | 请求中省略正文属性，仍能核对调用关系、状态、时间和已知用量 |
| 睡眠查询无数据或异常 | 正常空结果按原样保留，查询异常记录错误。若 Agent 恢复并完成答复，根节点可成功 |
| 本轮失败或取消 | 已执行节点保留，终止时间和错误类别正确。没有虚构的最终答复或后续步骤 |
| 网络故障、账号切换、切后台和退出 | 重试有上限，队列满或超时导致的丢弃可计数。不同账号的数据不混发，上报不阻塞问答 |

### 7.3 交付记录

每个接入端在联调记录中列明以下内容。

- **环境**包括组件版本、`service.name`、所选编码和正文开关状态。使用导出器时附上版本。
- **结果**包括场景、Trace ID、HTTP 状态、拒收或告警信息，以及六项观测需求的核对结果。
- **差异**包括计时边界差异、缺失或截断的内容、未覆盖的场景。

双方使用 Trace ID 和合成数据核对，不交换真实用户正文或鉴权凭据。

## 8. 参考规范

| 查阅内容 | 官方规范 |
| --- | --- |
| 上报协议与响应 | [OTLP/HTTP](https://github.com/open-telemetry/opentelemetry-proto/blob/main/docs/specification.md#otlphttp) · [Trace 请求和响应定义](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/collector/trace/v1/trace_service.proto) |
| 节点导出与跨进程关联 | [OpenTelemetry Span 处理与导出](https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/trace/sdk.md#built-in-span-processors) · [W3C Trace Context](https://github.com/w3c/trace-context) |
| GenAI 语义约定 v1.41.0 | [模型与工具](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-spans.md) · [Agent 与工作流](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-agent-spans.md) |
| 消息结构 v1.41.0 | [输入消息](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-input-messages.json) · [输出消息](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-output-messages.json) |

字段名称和消息结构沿用官方规范。鉴权方式、一期必填范围、取消分类和验收条件由本项目约定。
