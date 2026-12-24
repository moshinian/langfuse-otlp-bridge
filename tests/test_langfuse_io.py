import base64
import copy
import json

import pytest
from google.protobuf.json_format import MessageToDict, ParseDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from bridge_service.langfuse_io import adapt_trace_request


def trace(attributes):
    return {"resourceSpans": [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": "io-compat-test"}},
    ]}, "scopeSpans": [{"scope": {"name": "test"}, "spans": [{
        "traceId": "a" * 32, "spanId": "b" * 16, "name": "chat_turn",
        "startTimeUnixNano": "1796200000000000000", "endTimeUnixNano": "1796200001000000000",
        "attributes": attributes,
    }]}]}]}


def attribute(key, value):
    return {"key": key, "value": {"stringValue": json.dumps(value, ensure_ascii=False)}}


def attrs(payload):
    return payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]


def protobuf_payload(payload):
    # OTLP JSON IDs are hex; protobuf's generic JSON codec expects Base64 bytes.
    payload = copy.deepcopy(payload)
    for resource in payload["resourceSpans"]:
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                for key in ("traceId", "spanId", "parentSpanId"):
                    if key in span:
                        span[key] = base64.b64encode(bytes.fromhex(span[key])).decode()
    return ParseDict(payload, ExportTraceServiceRequest())


def adapt(payload, encoding):
    if encoding == "json":
        body = json.dumps(payload, ensure_ascii=False).encode()
        result = adapt_trace_request(body, "application/json; charset=utf-8")
        return json.loads(result)
    body = protobuf_payload(payload).SerializeToString()
    result = adapt_trace_request(body, "application/x-protobuf")
    decoded = MessageToDict(ExportTraceServiceRequest.FromString(result))
    for resource in decoded["resourceSpans"]:
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                for key in ("traceId", "spanId", "parentSpanId"):
                    if key in span:
                        span[key] = base64.b64decode(span[key]).hex()
    return decoded


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
def test_text_preview_preserves_source_messages_and_all_other_trace_fields(encoding):
    user = [{"role": "user", "parts": [{"type": "text", "content": "请将 hello 转成大写。"}]}]
    reply = [{"role": "assistant", "parts": [
        {"type": "text", "content": "HEL"}, {"type": "text", "content": "LO"},
    ], "finish_reason": "stop"}]
    payload = trace([
        attribute("gen_ai.input.messages", user), attribute("gen_ai.output.messages", reply),
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "42"}},
    ])
    original = copy.deepcopy(payload)
    result = adapt(payload, encoding)
    values = {item["key"]: item["value"] for item in attrs(result)}
    for field, expected in [("input", "请将 hello 转成大写。"), ("output", "HELLO")]:
        display = json.loads(values[f"langfuse.observation.{field}"]["stringValue"])
        assert display[-1]["content"] == expected
        assert display[-1]["parts"] == (user if field == "input" else reply)[-1]["parts"]
    attrs(result)[:] = [a for a in attrs(result) if not a["key"].startswith("langfuse.")]
    assert result == original
    assert payload == original


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
@pytest.mark.parametrize("parts", [
    [{"type": "tool_call", "id": "call-1", "name": "tool", "arguments": {"text": "x"}}],
    [{"type": "text", "content": "图片"}, {"type": "image", "uri": "synthetic://image"}],
    [{"type": "future-type", "payload": {"nested": [1, True, "value"]}}],
])
def test_structured_parts_are_visible_without_losing_fields(encoding, parts):
    messages = [{"role": "assistant", "parts": parts, "finish_reason": "tool_calls"}]
    result = adapt(trace([attribute("gen_ai.output.messages", messages)]), encoding)
    display = json.loads(attrs(result)[-1]["value"]["stringValue"])
    assert json.loads(display[0]["content"]) == parts
    assert display[0]["parts"] == parts
    assert display[0]["finish_reason"] == "tool_calls"


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
@pytest.mark.parametrize("conflict", [
    attribute("langfuse.observation.input", "explicit"),
    {"key": "langfuse.observation.input", "value": {"stringValue": ""}},
    attribute("gen_ai.input.messages", [{"role": "user", "parts": [{"type": "image"}]}]),
])
def test_conflicting_input_skips_only_input_and_adaptation_is_idempotent(encoding, conflict):
    messages = [{"role": "user", "parts": [{"type": "text", "content": "x"}]}]
    original = trace([
        attribute("gen_ai.input.messages", messages),
        conflict,
        attribute("gen_ai.output.messages", messages),
    ])
    result = adapt(original, encoding)
    assert attrs(result)[:-1] == attrs(original)
    assert attrs(result)[-1]["key"] == "langfuse.observation.output"
    assert adapt(result, encoding) == result


@pytest.mark.parametrize("messages", [
    [], [{"role": "user", "content": "existing"}],
    [{"role": "user", "content": "", "parts": [{"type": "text", "content": "x"}]}],
    [{"role": "user", "parts": []}], [{"parts": ["no role"]}], "not JSON",
])
@pytest.mark.parametrize("encoding", ["json", "protobuf"])
def test_empty_existing_or_malformed_messages_do_not_generate_io(messages, encoding):
    payload = trace([attribute("gen_ai.input.messages", messages)])
    assert adapt(payload, encoding) == payload


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
def test_structured_otlp_anyvalue_messages(encoding):
    message = {"kvlistValue": {"values": [
        {"key": "role", "value": {"stringValue": "user"}},
        {"key": "parts", "value": {"arrayValue": {"values": [
            {"kvlistValue": {"values": [
                {"key": "type", "value": {"stringValue": "text"}},
                {"key": "content", "value": {"stringValue": "你好"}},
            ]}},
        ]}}},
    ]}}
    payload = trace([{"key": "gen_ai.input.messages", "value": {
        "arrayValue": {"values": [message]},
    }}])
    result = adapt(payload, encoding)
    assert attrs(result)[0] == attrs(payload)[0]
    assert json.loads(attrs(result)[1]["value"]["stringValue"])[0]["content"] == "你好"


def test_unknown_protobuf_fields_survive_adaptation():
    payload = trace([attribute("gen_ai.input.messages", [
        {"role": "user", "parts": [{"type": "text", "content": "hello"}]},
    ])])
    unknown = b"\xa0\x06\x07"  # Unknown top-level field 100, varint 7.
    body = protobuf_payload(payload).SerializeToString() + unknown
    result = adapt_trace_request(body, "application/x-protobuf")
    assert result.endswith(unknown)
    assert b"langfuse.observation.input" in result


@pytest.mark.parametrize(("body", "content_type"), [
    (b"not-json", "application/json"), (b"\xff", "application/json"),
    (b'{"resourceSpans":[null]}', "application/json"),
    (b'{"resourceSpans":[]}', "application/json"),
    (b"\xff", "application/x-protobuf"), (b"\x0a\x00", "application/x-protobuf"),
])
def test_unmodified_and_invalid_requests_keep_original_bytes(body, content_type):
    assert adapt_trace_request(body, content_type) == body


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
@pytest.mark.parametrize("error", [TypeError, KeyError, ValueError, AttributeError])
def test_conversion_bugs_are_not_silently_treated_as_invalid_input(monkeypatch, encoding, error):
    def broken_conversion(value):
        raise error("conversion bug")

    monkeypatch.setattr("bridge_service.langfuse_io._display_messages", broken_conversion)
    payload = trace([attribute("gen_ai.input.messages", [
        {"role": "user", "parts": [{"type": "text", "content": "hello"}]},
    ])])
    with pytest.raises(error, match="conversion bug"):
        adapt(payload, encoding)


@pytest.mark.parametrize("encoding", ["json", "protobuf"])
def test_invalid_input_messages_do_not_prevent_valid_output_adaptation(encoding):
    payload = trace([
        {"key": "gen_ai.input.messages", "value": {"stringValue": "{"}},
        attribute("gen_ai.output.messages", [
            {"role": "assistant", "parts": [{"type": "text", "content": "HELLO"}]},
        ]),
    ])
    result = adapt(payload, encoding)
    assert attrs(result)[:2] == attrs(payload)
    assert [item["key"] for item in attrs(result)[2:]] == ["langfuse.observation.output"]


@pytest.mark.parametrize("messages", [
    '[{"role":"user","parts":[{"type":"text","content":"\\ud800"}]}]',
    '[{"role":"user","parts":[{"type":"future","value":NaN}]}]',
])
@pytest.mark.parametrize("encoding", ["json", "protobuf"])
def test_nonserializable_message_content_keeps_original_request(messages, encoding):
    payload = trace([{"key": "gen_ai.input.messages", "value": {"stringValue": messages}}])
    assert adapt(payload, encoding) == payload
