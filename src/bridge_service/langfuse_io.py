"""Add Langfuse display attributes without rewriting the source GenAI messages."""

import json
from collections.abc import Iterator
from typing import Any

from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

_FIELDS = (
    ("gen_ai.input.messages", "langfuse.observation.input"),
    ("gen_ai.output.messages", "langfuse.observation.output"),
)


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


def _additions(attributes: list[dict[str, Any]]) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    keys = [item.get("key") for item in attributes]
    for source, target in _FIELDS:
        # An explicit vendor value wins, including intentionally empty values.
        if target in keys or keys.count(source) != 1:
            continue
        item = next(item for item in attributes if item.get("key") == source)
        try:
            value = _value(item.get("value"))
        except (ValueError, TypeError, KeyError, RecursionError):
            # Collector remains responsible for malformed OTLP; never log message content.
            continue
        # Conversion errors are programming errors, not malformed OTLP decoding.
        display = _display_messages(value)
        if display is not None:
            result.append((target, display))
    return result


def _objects(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _json_spans(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for resource in _objects(payload.get("resourceSpans")):
        for scope in _objects(resource.get("scopeSpans")):
            yield from _objects(scope.get("spans"))


def adapt_trace_request(body: bytes, content_type: str) -> bytes:
    """Decode tolerantly; let conversion bugs surface instead of silently skipping adaptation."""
    if content_type.split(";", 1)[0].strip().lower() == "application/json":
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return body
        if not isinstance(payload, dict):
            return body
        changed = False
        for span in _json_spans(payload):
            attributes = span.get("attributes", [])
            extra = _additions(_objects(attributes))
            if extra:
                attributes.extend(
                    {"key": key, "value": {"stringValue": value}} for key, value in extra
                )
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
                extra = _additions([
                    {"key": item.key, "value": MessageToDict(item.value)}
                    for item in span.attributes
                    if item.key in {key for pair in _FIELDS for key in pair}
                ])
                for key, value in extra:
                    span.attributes.add(key=key).value.string_value = value
                    changed = True
    # Native protobuf parsing/serialization retains unknown fields, unlike JSON conversion.
    return request.SerializeToString() if changed else body
