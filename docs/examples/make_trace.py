#!/usr/bin/env python3
"""Generate one synthetic OTLP/HTTP JSON trace; write JSON to stdout, IDs to stderr.

No network requests, real model calls, credentials or user data are involved.
Token counts and the model name are test fixtures, not billing evidence.
"""

import json
import sys
import time
import uuid


def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def attributes(values):
    result = []
    for key, value in values.items():
        if isinstance(value, int):
            encoded = {"intValue": str(value)}
        elif isinstance(value, list):
            encoded = {"arrayValue": {"values": [{"stringValue": v} for v in value]}}
        else:
            encoded = {"stringValue": value}
        result.append({"key": key, "value": encoded})
    return result


def text_message(role, content):
    return {"role": role, "parts": [{"type": "text", "content": content}]}


def make_trace():
    trace_id = uuid.uuid4().hex
    ids = [uuid.uuid4().hex[:16] for _ in range(5)]
    session_id = "owner-probe-" + uuid.uuid4().hex
    # All spans end in the recent past; timestamps are nanoseconds, not milliseconds.
    start = time.time_ns() - 2_000_000_000
    common = {
        "user.id": "synthetic-owner-test",
        "session.id": session_id,
        "gen_ai.conversation.id": session_id,
        "suunto.trace.tags": ["integration-test", "synthetic"],
    }

    def span(index, name, operation, begin_ms, end_ms, parent, extra):
        value = {
            "traceId": trace_id,
            "spanId": ids[index],
            "name": name,
            "kind": 3 if operation == "chat" else 1,
            "startTimeUnixNano": str(start + begin_ms * 1_000_000),
            "endTimeUnixNano": str(start + end_ms * 1_000_000),
            "attributes": attributes({**common, "gen_ai.operation.name": operation, **extra}),
            "status": {"code": 1},
        }
        if parent is not None:
            value["parentSpanId"] = ids[parent]
        return value

    system = text_message("system", "你是用于 OTLP 联调的测试助手。按工具返回结果作答。")
    user = text_message("user", "请将 hello 转成大写。")
    args = {"text": "hello"}
    result = {"text": "HELLO"}
    tool_call = {"role": "assistant", "parts": [
        {"type": "tool_call", "id": "call-1", "name": "uppercase", "arguments": args}
    ]}
    tool_result = {"role": "tool", "parts": [
        {"type": "tool_call_response", "id": "call-1", "response": result}
    ]}
    final = {**text_message("assistant", "HELLO"), "finish_reason": "stop"}
    root_io = {
        "gen_ai.input.messages": json_text([user]),
        "gen_ai.output.messages": json_text([final]),
    }
    model = {
        "gen_ai.request.model": "example-model",
        "gen_ai.response.model": "example-model",
        "suunto.usage.scope": "provider_request",
    }
    spans = [
        span(0, "chat_turn", "invoke_workflow", 0, 900, None, {
            **root_io, "suunto.usage.scope": "turn_total",
            "gen_ai.usage.input_tokens": 70, "gen_ai.usage.output_tokens": 14,
        }),
        span(1, "coach.run", "invoke_workflow", 10, 880, 0, root_io),
        span(2, "chat example-model", "chat", 20, 200, 1, {
            **model, "suunto.request.phase": "tool_loop",
            "gen_ai.input.messages": json_text([system, user]),
            "gen_ai.output.messages": json_text([{**tool_call, "finish_reason": "tool_calls"}]),
            "gen_ai.usage.input_tokens": 30, "gen_ai.usage.output_tokens": 6,
        }),
        span(3, "uppercase", "execute_tool", 210, 300, 1, {
            "gen_ai.tool.name": "uppercase", "gen_ai.tool.call.id": "call-1",
            "gen_ai.tool.call.arguments": json_text(args),
            "gen_ai.tool.call.result": json_text(result),
        }),
        span(4, "chat example-model", "chat", 310, 850, 1, {
            **model, "suunto.request.phase": "finalization",
            "gen_ai.input.messages": json_text([system, user, tool_call, tool_result]),
            "gen_ai.output.messages": json_text([final]),
            "gen_ai.usage.input_tokens": 40, "gen_ai.usage.output_tokens": 8,
        }),
    ]
    request = {"resourceSpans": [{
        "resource": {"attributes": attributes({
            "service.name": "sdk-app-owner-probe",
            "service.version": "1.0",
            "deployment.environment.name": "test",
        })},
        "scopeSpans": [{
            "scope": {"name": "bridge.owner-contract.example", "version": "1.0"},
            "spans": spans,
        }],
    }]}
    return request, trace_id, session_id


if __name__ == "__main__":
    request, trace_id, session_id = make_trace()
    print(f"trace_id={trace_id} session_id={session_id} spans=5 expected_tokens=84", file=sys.stderr)
    print(json.dumps(request, ensure_ascii=False, indent=2))
