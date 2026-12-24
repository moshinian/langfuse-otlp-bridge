import asyncio
import gzip
from contextlib import asynccontextmanager

import httpx
import pytest
from google.rpc.status_pb2 import Status

from bridge_service.app import create_app
from bridge_service.config import Settings

HEADERS = {"Content-Type": "application/json", "STTAuthorization": "test-credential"}


async def accept(token, client):
    assert token == "test-credential"
    return True


def reply(status=200, body=b"{}", headers=None):
    return httpx.Response(
        status,
        headers=headers or {"content-type": "application/json"},
        stream=httpx.ByteStream(body),
    )


@asynccontextmanager
async def running(*, authenticate=None, handler=None, settings=None):
    def unexpected(request):
        raise AssertionError("Unauthenticated requests must never reach the Collector")

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler or unexpected))
    app = create_app(settings or Settings(), authenticate=authenticate, client=upstream)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as browser:
            yield browser


def test_foundation_rejects_requests_without_cloud_adapter():
    async def scenario():
        consumed = False

        async def body():
            nonlocal consumed
            consumed = True
            yield b"private-telemetry"

        async with running() as browser:
            assert (await browser.get("/healthz")).status_code == 200
            assert (await browser.get("/readyz")).status_code == 503
            assert (await browser.post("/v1/traces", json={})).status_code == 401
            result = await browser.post("/v1/traces", headers=HEADERS, content=body())
            assert result.status_code == 503
            assert result.json()["code"] == 14
            assert not consumed
            for path in ("/docs", "/openapi.json", "/v1/logs", "/v1/metrics"):
                assert (await browser.get(path)).status_code == 404
            assert (await browser.get("/v1/traces")).status_code == 405

    asyncio.run(scenario())


@pytest.mark.parametrize("token", ["", " ", " padded", "padded ", "bad\tvalue"])
def test_invalid_credential_header(token):
    async def scenario():
        async with running() as browser:
            result = await browser.post(
                "/v1/traces", headers={**HEADERS, "STTAuthorization": token}
            )
            assert result.status_code == 401

    asyncio.run(scenario())


@pytest.mark.parametrize("content_type", ["application/x-protobuf", "Application/X-Protobuf ; v=1"])
def test_duplicate_credential_and_protobuf_errors(content_type):
    async def scenario():
        async with running() as browser:
            result = await browser.post(
                "/v1/traces",
                headers=[
                    ("Content-Type", content_type),
                    ("STTAuthorization", "first"),
                    ("STTAuthorization", "second"),
                ],
            )
            assert result.status_code == 401
            assert result.headers["content-type"] == "application/x-protobuf"
            assert Status.FromString(result.content).code == 16

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("headers", "body", "status"),
    [
        ({"Content-Type": "text/plain"}, b"{}", 415),
        ({"Content-Encoding": "gzip"}, b"{}", 415),
        ({"Content-Length": "-1"}, b"{}", 400),
        ({"Content-Length": "invalid"}, b"{}", 400),
        ({}, b"12345", 413),
    ],
)
def test_request_limits(headers, body, status):
    async def scenario():
        async with running(settings=Settings(max_request_bytes=4)) as browser:
            result = await browser.post("/v1/traces", headers=HEADERS | headers, content=body)
            assert result.status_code == status

    asyncio.run(scenario())


def test_streaming_size_limit_without_content_length():
    async def body():
        yield b"123"
        yield b"45"

    async def scenario():
        async with running(authenticate=accept, settings=Settings(max_request_bytes=4)) as browser:
            result = await browser.post("/v1/traces", headers=HEADERS, content=body())
            assert result.status_code == 413

    asyncio.run(scenario())


@pytest.mark.parametrize("encoding", ["application/json", "application/x-protobuf"])
def test_authenticated_forwarding_preserves_bytes_and_partial_success(encoding):
    body = b'{"resourceSpans":[]}' if encoding.endswith("json") else b"\x0a\x00"
    response_body = (
        b'{"partialSuccess":{"rejectedSpans":"1"}}'
        if encoding.endswith("json")
        else b"\x0a\x02\x08\x01"
    )

    def handler(request):
        assert str(request.url) == "http://bridge:4318/v1/traces"
        assert request.content == body
        assert request.headers["content-type"] == encoding
        for header in ("sttauthorization", "authorization", "x-authenticated-user-id", "cookie"):
            assert header not in request.headers
        return reply(body=response_body, headers={"content-type": encoding})

    async def scenario():
        async with running(authenticate=accept, handler=handler) as browser:
            result = await browser.post(
                "/v1/traces",
                headers=HEADERS
                | {"Content-Type": encoding, "Authorization": "secret", "Cookie": "private=value"},
                content=body,
            )
            assert result.status_code == 200
            assert result.content == response_body
            assert result.headers["content-type"] == encoding

    asyncio.run(scenario())


def test_upstream_encoding_retry_after_and_status_are_preserved():
    body = gzip.compress(b'{"code":14,"message":"busy"}')

    def handler(request):
        return reply(
            503,
            body,
            {"content-type": "application/json", "content-encoding": "gzip", "retry-after": "5"},
        )

    async def scenario():
        async with running(authenticate=accept, handler=handler) as browser:
            result = await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            assert result.status_code == 503
            assert result.content == gzip.decompress(body)
            assert result.headers["retry-after"] == "5"

    asyncio.run(scenario())


def test_shared_client_credentials_are_not_forwarded():
    async def authenticate(token, client):
        client.headers["STTAuthorization"] = token
        client.cookies.set("session", "cloud-cookie", domain="bridge")
        return True

    def handler(request):
        assert "sttauthorization" not in request.headers
        assert "cookie" not in request.headers
        return reply()

    async def scenario():
        async with running(authenticate=authenticate, handler=handler) as browser:
            assert (
                await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            ).status_code == 200

    asyncio.run(scenario())


def test_oversized_collector_response_is_rejected(monkeypatch):
    monkeypatch.setattr("bridge_service.forwarder.MAX_RESPONSE_BYTES", 4)

    async def scenario():
        async with running(
            authenticate=accept, handler=lambda request: reply(body=b"12345")
        ) as browser:
            assert (
                await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            ).status_code == 502

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [False, httpx.ReadTimeout("private-error")])
def test_cloud_rejection_and_failure_never_forward(failure, caplog):
    async def authenticate(token, client):
        if isinstance(failure, Exception):
            raise failure
        return failure

    async def scenario():
        async with running(authenticate=authenticate) as browser:
            result = await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            assert result.status_code == (503 if isinstance(failure, Exception) else 401)
            assert "private-error" not in result.text

    asyncio.run(scenario())
    assert "private-error" not in caplog.text
    assert "test-credential" not in caplog.text


@pytest.mark.parametrize(
    ("failure", "status"),
    [(httpx.ReadTimeout("private-error"), 504), (httpx.ConnectError("x"), 502)],
)
def test_collector_failure(failure, status):
    def handler(request):
        raise failure

    async def scenario():
        async with running(authenticate=accept, handler=handler) as browser:
            result = await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            assert result.status_code == status

    asyncio.run(scenario())


def test_timeout_and_concurrency_release_slots():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def authenticate(token, client):
            entered.set()
            await release.wait()
            return True

        settings = Settings(max_in_flight=1, request_timeout=0.1)
        async with running(authenticate=authenticate, settings=settings) as browser:
            first = asyncio.create_task(browser.post("/v1/traces", headers=HEADERS, content=b"{}"))
            await entered.wait()
            assert (
                await browser.post("/v1/traces", headers=HEADERS, content=b"{}")
            ).status_code == 503
            assert (await first).status_code == 503
            # The expired request released its slot, so the next request reaches authentication.
            entered.clear()
            second = asyncio.create_task(browser.post("/v1/traces", headers=HEADERS, content=b"{}"))
            await asyncio.wait_for(entered.wait(), timeout=1)
            assert (await second).status_code == 503

    asyncio.run(scenario())


def test_readiness_tracks_collector():
    healthy = False

    def handler(request):
        assert str(request.url) == "http://bridge:13133/"
        return reply(200 if healthy else 503)

    async def scenario():
        nonlocal healthy
        async with running(authenticate=accept, handler=handler) as browser:
            assert (await browser.get("/readyz")).status_code == 503
            healthy = True
            assert (await browser.get("/readyz")).status_code == 200

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_request_bytes": 0},
        {"max_in_flight": 0},
        {"request_timeout": float("nan")},
        {"collector_endpoint": "http://secret@collector:4318/v1/traces"},
        {"collector_endpoint": "http://collector:4318/arbitrary"},
        {"cloud_auth_service": "cloud-application-apiextension"},
    ],
)
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        Settings(**kwargs)


@pytest.mark.parametrize("content_type", ["application/json", "Application/JSON ; charset=utf-8"])
def test_io_adaptation_runs_after_auth_and_bounds_expanded_payload(content_type):
    import json

    headers = HEADERS | {"Content-Type": content_type}
    source = {"resourceSpans": [{"scopeSpans": [{"spans": [{"attributes": [{
        "key": "gen_ai.input.messages", "value": {"stringValue": json.dumps([
            {"role": "user", "parts": [{"type": "text", "content": "hello"}]},
        ])},
    }]}]}]}]}
    body = json.dumps(source).encode()

    def handler(request):
        assert request.headers["content-type"] == content_type
        attributes = json.loads(request.content)["resourceSpans"][0]["scopeSpans"][0][
            "spans"][0]["attributes"]
        assert attributes[0] == source["resourceSpans"][0]["scopeSpans"][0][
            "spans"][0]["attributes"][0]
        assert attributes[1]["key"] == "langfuse.observation.input"
        assert "sttauthorization" not in request.headers
        return reply()

    async def scenario():
        async with running(authenticate=accept, handler=handler) as browser:
            response = await browser.post("/v1/traces", headers=headers, content=body)
            assert response.status_code == 200
        async with running(
            authenticate=accept, settings=Settings(max_request_bytes=len(body)),
        ) as browser:
            response = await browser.post("/v1/traces", headers=headers, content=body)
            assert response.status_code == 413

    asyncio.run(scenario())
