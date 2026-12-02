import asyncio
import json

import httpx
import pytest

from bridge_service.app import create_app
from bridge_service.cloud_auth import CloudAuthUnavailable, authenticate
from bridge_service.config import Settings


@pytest.mark.parametrize(
    ("decision", "status", "forwarded"),
    [
        (b"true", 200, True),
        (b"false", 401, False),
        (b'"true"', 503, False),
        (b'{"valid":true}', 503, False),
        (b"null", 503, False),
        (b"1", 503, False),
        (b"not-json", 503, False),
        (b" " * 65 + b"true", 503, False),
        (302, 503, False),
        (500, 503, False),
        (httpx.ReadTimeout("private-error"), 503, False),
    ],
)
def test_private_discovery_auth_and_forwarding(decision, status, forwarded, caplog):
    calls = []

    def handler(request):
        calls.append(request)
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        if request.url.host == "nacos.internal":
            assert "sttauthorization" not in request.headers
            assert dict(request.url.params) == {
                "serviceName": "cloud-application-apiextension",
                "namespaceId": "test",
                "groupName": "DEFAULT_GROUP",
                "healthyOnly": "true",
            }
            return httpx.Response(
                200,
                json={
                    "hosts": [
                        {"ip": "172.31.0.207", "port": 60812, "healthy": True, "enabled": True},
                    ]
                },
            )
        if request.url.host == "172.31.0.207":
            assert str(request.url) == (
                "http://172.31.0.207:60812/apiextension/api/agentdata/data/auth"
            )
            assert request.method == "GET"
            assert request.headers["sttauthorization"] == "private-test-key"
            assert request.extensions["timeout"]["read"] == 3
            if isinstance(decision, Exception):
                raise decision
            if isinstance(decision, int):
                return httpx.Response(decision, headers={"Location": "https://public.invalid"})
            return httpx.Response(200, content=decision)
        assert str(request.url) == "http://bridge:4318/v1/traces"
        assert "sttauthorization" not in request.headers
        assert request.content == b'{"resourceSpans":[]}'
        return httpx.Response(200, stream=httpx.ByteStream(b"{}"))

    async def scenario():
        settings = Settings(
            cloud_auth_service="cloud-application-apiextension",
            nacos_address="nacos.internal:8848",
        )
        upstream = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            headers={"Authorization": "must-not-leak"},
            cookies={"session": "must-not-leak"},
        )
        app = create_app(settings, client=upstream)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test"
            ) as browser:
                result = await browser.post(
                    "/v1/traces",
                    headers={
                        "Content-Type": "application/json",
                        "STTAuthorization": "private-test-key",
                    },
                    content=b'{"resourceSpans":[]}',
                )
                assert result.status_code == status
                assert "private-error" not in result.text

    asyncio.run(scenario())
    assert any(request.url.host == "bridge" for request in calls) is forwarded
    assert "private-test-key" not in caplog.text
    assert "private-error" not in caplog.text


@pytest.mark.parametrize(
    "discovery",
    [
        {"hosts": []},
        {"hosts": [{"ip": "172.31.0.207", "port": 60812, "healthy": False, "enabled": True}]},
        {"hosts": [{"ip": "172.31.0.207", "port": 60812, "healthy": True, "enabled": False}]},
        {"hosts": [{"ip": "public.invalid", "port": 60812, "healthy": True, "enabled": True}]},
        {"hosts": [{"ip": "172.31.0.207", "port": 0, "healthy": True, "enabled": True}]},
        {"hosts": None},
        {},
        None,
        503,
        httpx.ConnectError("private-discovery-error"),
    ],
)
def test_unavailable_discovery_never_sends_user_key(discovery):
    def handler(request):
        assert request.url.host == "nacos.internal"
        assert "sttauthorization" not in request.headers
        if isinstance(discovery, Exception):
            raise discovery
        if isinstance(discovery, int):
            return httpx.Response(discovery)
        return httpx.Response(200, content=json.dumps(discovery).encode())

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises((CloudAuthUnavailable, httpx.HTTPError)):
                await authenticate(
                    "private-test-key",
                    client,
                    settings=Settings(
                        cloud_auth_service="cloud-application-apiextension",
                        nacos_address="nacos.internal:8848",
                    ),
                )

    asyncio.run(scenario())
