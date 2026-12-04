import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from v2.nacos import ClientConfigBuilder, Instance, NacosException, Service
from v2.nacos.naming.remote.naming_grpc_client_proxy import NamingGRPCClientProxy

from bridge_service import cloud_auth
from bridge_service.app import create_app
from bridge_service.cloud_auth import CloudAuthUnavailable, authenticate, naming_client
from bridge_service.config import Settings

SETTINGS = Settings(
    cloud_auth_service="cloud-application-apiextension", nacos_address="nacos.internal:8848"
)


@pytest.fixture
def discovery(monkeypatch, tmp_path):
    state = SimpleNamespace(
        hosts=[Instance(ip="172.31.0.207", port=60812)],
        error=None,
        proxies=[],
        queries=[],
    )
    logger = logging.getLogger("naming")
    handlers = set(logger.handlers)
    monkeypatch.setattr(
        cloud_auth, "ClientConfigBuilder",
        lambda: ClientConfigBuilder().log_dir(str(tmp_path / "logs"))
        .cache_dir(str(tmp_path / "cache")),
    )

    async def start(proxy):
        proxy.rpc_client = AsyncMock()
        state.proxies.append(proxy)

    async def subscribe(proxy, service, group, clusters):
        state.queries.append((service, group, clusters))
        if state.error:
            raise state.error
        result = Service(name=service, groupName=group, hosts=state.hosts, lastRefTime=1)
        await proxy.service_info_cache.process_service(result)
        return result

    monkeypatch.setattr(NamingGRPCClientProxy, "start", start)
    monkeypatch.setattr(NamingGRPCClientProxy, "subscribe", subscribe)
    register = AsyncMock(side_effect=AssertionError("Bridge must not register itself"))
    monkeypatch.setattr(NamingGRPCClientProxy, "register_instance", register)
    yield state
    register.assert_not_called()
    for proxy in state.proxies:
        proxy.rpc_client.shutdown.assert_awaited_once()
        assert proxy.redo_service._listen_task.done()
    for handler in set(logger.handlers) - handlers:
        logger.removeHandler(handler)
        handler.close()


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
def test_private_discovery_auth_and_forwarding(decision, status, forwarded, caplog, discovery):
    calls = []

    def handler(request):
        calls.append(request)
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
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
        assert upstream.is_closed

    asyncio.run(scenario())
    assert any(request.url.host == "bridge" for request in calls) is forwarded
    assert "private-test-key" not in caplog.text
    assert "private-error" not in caplog.text


@pytest.mark.parametrize(
    "hosts",
    [
        [],
        [Instance(ip="172.31.0.207", port=60812, healthy=False)],
        [Instance(ip="172.31.0.207", port=60812, enabled=False)],
        [Instance(ip="172.31.0.207", port=60812, weight=0)],
        [Instance(ip="public.invalid", port=60812)],
        [Instance(ip="172.31.0.207", port=0)],
        [Instance(ip="172.31.0.207", port=65536)],
    ],
)
def test_unavailable_discovery_never_sends_user_key(hosts, discovery):
    discovery.hosts = hosts

    def handler(request):
        raise AssertionError("Discovery failure must prevent all outbound HTTP")

    async def scenario():
        async with naming_client(SETTINGS) as naming:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                with pytest.raises(CloudAuthUnavailable):
                    await authenticate("private-test-key", client, settings=SETTINGS, naming=naming)

    asyncio.run(scenario())


@pytest.mark.parametrize("error", [NacosException(500, "private-error"), TimeoutError()])
def test_discovery_errors_return_503(error, discovery, caplog):
    discovery.error = error

    def handler(request):
        raise AssertionError("Discovery failure must prevent all outbound HTTP")

    async def scenario():
        app = create_app(SETTINGS, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test"
            ) as browser:
                response = await browser.post(
                    "/v1/traces", content=b"{}",
                    headers={"Content-Type": "application/json", "STTAuthorization": "private-key"},
                )
                assert response.status_code == 503
                assert "private-error" not in response.text

    asyncio.run(scenario())
    assert "private-key" not in caplog.text
    assert "private-error" not in caplog.text


def test_sdk_cache_updates_and_empty_push_do_not_cache_auth_decisions(discovery):
    calls = []

    def handler(request):
        calls.append((request.url.host, request.headers["STTAuthorization"]))
        return httpx.Response(200, content=b"true")

    async def scenario():
        async with naming_client(SETTINGS) as naming:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                for token in ("first-key", "second-key"):
                    assert await authenticate(token, client, settings=SETTINGS, naming=naming)
                assert discovery.queries == [(SETTINGS.cloud_auth_service, "DEFAULT_GROUP", "")]
                await naming.service_info_holder.process_service(Service(
                    name=SETTINGS.cloud_auth_service, groupName="DEFAULT_GROUP", lastRefTime=2,
                    hosts=[Instance(ip="172.31.0.208", port=60812)],
                ))
                assert await authenticate("third-key", client, settings=SETTINGS, naming=naming)
                await naming.service_info_holder.process_service(Service(
                    name=SETTINGS.cloud_auth_service, groupName="DEFAULT_GROUP", lastRefTime=3,
                    hosts=[],
                ))
                with pytest.raises(CloudAuthUnavailable):
                    await authenticate("fourth-key", client, settings=SETTINGS, naming=naming)
                assert len(discovery.queries) == 1

    asyncio.run(scenario())
    assert calls == [
        ("172.31.0.207", "first-key"),
        ("172.31.0.207", "second-key"),
        ("172.31.0.208", "third-key"),
    ]


@pytest.mark.parametrize("failure", ["error", "timeout", "cancel"])
def test_startup_failure_closes_sdk_tasks(failure, discovery, monkeypatch):
    start = NamingGRPCClientProxy.start

    async def fail(proxy):
        await start(proxy)
        if failure == "error":
            raise NacosException(500, "startup failed")
        if failure == "cancel":
            raise asyncio.CancelledError
        await asyncio.Event().wait()

    monkeypatch.setattr(NamingGRPCClientProxy, "start", fail)

    async def scenario():
        settings = Settings(cloud_auth_service="auth", nacos_address="nacos:8848",
                            cloud_auth_timeout=0.01)
        with pytest.raises((NacosException, TimeoutError, asyncio.CancelledError)):
            async with naming_client(settings):
                pytest.fail("Failed discovery startup must not expose an authenticator")

    asyncio.run(scenario())
