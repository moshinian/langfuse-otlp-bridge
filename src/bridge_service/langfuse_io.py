"""Add Langfuse display attributes without rewriting the source GenAI messages."""

import json
from collections.abc import Iterable, Iterator
from typing import Any

from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import KeyValue

JSON_TYPE = "application/json"
PROTOBUF_TYPE = "application/x-protobuf"
_FIELDS = (
    ("gen_ai.input.messages", "langfuse.observation.input"),
    ("gen_ai.output.messages", "langfuse.observation.output"),
)
_IO_KEYS = frozenset(key for pair in _FIELDS for key in pair)


def media_type(content_type: str) -> str:
    if content_type in (JSON_TYPE, PROTOBUF_TYPE):
        return content_type
    return content_type.partition(";")[0].strip().lower()


def _json(value: object) -> str | None:
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        text.encode("utf-8")  # Reject invalid Unicode before assigning protobuf string fields.
        return text
    except (ValueError, RecursionError):
        return None


def _value(value: object) -> Any:
    """Decode just the message attribute's OTLP AnyValue, including structured messages."""
    if not isinstance(value, dict):
        return None
    if "stringValue" in value:
        return value["stringValue"]
    if "arrayValue" in value:
        return [_value(item) for item in value["arrayValue"]["values"]]
    if "kvlistValue" in value:
        return {item["key"]: _value(item["value"]) for item in value["kvlistValue"]["values"]}
    if "intValue" in value:
        return int(value["intValue"])
    for key in ("boolValue", "doubleValue"):
        if key in value:
            return value[key]
    return None


def _display_messages(value: object) -> str | None:
    try:
        messages = json.loads(value) if isinstance(value, str) else value
    except (ValueError, RecursionError):
        return None
    if not isinstance(messages, list) or not messages:
        return None
    result = []
    changed = False
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("role"), str):
            return None
        parts = message.get("parts")
        if message.get("content") is not None or not isinstance(parts, list) or not parts:
            result.append(message)
            continue
        # Text stays readable; tool/multimodal/unknown parts remain complete JSON.
        if all(
            isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("content"), str)
            for part in parts
        ):
            content = "".join(part["content"] for part in parts)
        else:
            content = _json(parts)
            if content is None:
                return None
        result.append({**message, "content": content})
        changed = True
    return _json(result) if changed else None


def _additions(attributes: Iterable[dict[str, Any] | KeyValue]) -> Iterator[tuple[str, str]]:
    fields = {}
    for item in attributes:
        key = item.get("key") if isinstance(item, dict) else item.key
        if isinstance(key, str) and key in _IO_KEYS:
            # Duplicate sources are ambiguous. Even an empty explicit target wins.
            fields[key] = None if key in fields else item
    for source, target in _FIELDS:
        item = fields.get(source)
        if item is None or target in fields:
            continue
        raw = item.get("value") if isinstance(item, dict) else MessageToDict(item.value)
        try:
            value = _value(raw)
        except (ValueError, TypeError, KeyError, RecursionError):
            # Collector remains responsible for malformed OTLP; never log message content.
            continue
        # Conversion errors are programming errors, not malformed OTLP decoding.
        display = _display_messages(value)
        if display is not None:
            yield target, display


def _objects(value: object) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _json_spans(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for resource in _objects(payload.get("resourceSpans")):
        for scope in _objects(resource.get("scopeSpans")):
            yield from _objects(scope.get("spans"))


def adapt_trace_request(body: bytes, content_type: str) -> bytes:
    """Decode tolerantly; let conversion bugs surface instead of silently skipping adaptation."""
    if media_type(content_type) == JSON_TYPE:
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return body
        if not isinstance(payload, dict):
            return body
        changed = False
        for span in _json_spans(payload):
            attributes = span.get("attributes", [])
            for key, value in _additions(_objects(attributes)):
                attributes.append({"key": key, "value": {"stringValue": value}})
                changed = True
        encoded = _json(payload) if changed else None
        return encoded.encode() if encoded is not None else body

    try:
        request = ExportTraceServiceRequest.FromString(body)
    except DecodeError:
        return body
    changed = False
    for resource in request.resource_spans:
        for scope in resource.scope_spans:
            for span in scope.spans:
                for key, value in _additions(span.attributes):
                    span.attributes.add(key=key).value.string_value = value
                    changed = True
    # Native protobuf parsing/serialization retains unknown fields, unlike JSON conversion.
    return request.SerializeToString() if changed else body
