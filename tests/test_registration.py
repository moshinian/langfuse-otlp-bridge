import asyncio
from unittest.mock import AsyncMock

from bridge_service import registration
from bridge_service.config import Settings


def test_registration_follows_readiness_and_deregisters_on_shutdown(monkeypatch):
    clients = []

    async def create(settings):
        client = AsyncMock()
        client.register_instance.return_value = True
        client.deregister_instance.return_value = True
        clients.append(client)
        return client

    monkeypatch.setattr(registration, "_create_client", create)

    async def scenario():
        stop = asyncio.Event()
        probes = iter([True, False, True])

        async def ready():
            try:
                return next(probes)
            except StopIteration:
                stop.set()
                return True

        settings = Settings(
            nacos_enabled=True, nacos_address="nacos.invalid:8848", nacos_ip="10.0.0.1"
        )
        await registration.maintain_registration(settings, ready, stop, interval=0)

    asyncio.run(scenario())
    assert len(clients) == 2
    for client in clients:
        client.register_instance.assert_awaited_once()
        parameters = client.register_instance.call_args.args[0]
        assert parameters.service_name == "langfuse-otlp-bridge"
        assert parameters.ephemeral is True
        assert parameters.ip == "10.0.0.1"
        assert parameters.port == 8443
        client.deregister_instance.assert_awaited_once()
        client.shutdown.assert_awaited_once()


def test_unready_instance_never_registers(monkeypatch):
    create = AsyncMock()
    monkeypatch.setattr(registration, "_create_client", create)

    async def scenario():
        stop = asyncio.Event()

        async def ready():
            stop.set()
            return False

        settings = Settings(
            nacos_enabled=True, nacos_address="nacos.invalid:8848", nacos_ip="10.0.0.1"
        )
        await registration.maintain_registration(settings, ready, stop, interval=0)

    asyncio.run(scenario())
    create.assert_not_awaited()


def test_registration_failure_closes_client_and_retries(monkeypatch):
    clients = []

    async def create(settings):
        client = AsyncMock()
        client.register_instance.return_value = len(clients) > 0
        client.deregister_instance.return_value = True
        clients.append(client)
        return client

    monkeypatch.setattr(registration, "_create_client", create)

    async def scenario():
        stop = asyncio.Event()

        async def ready():
            if len(clients) == 2:
                stop.set()
            return True

        settings = Settings(
            nacos_enabled=True, nacos_address="nacos.invalid:8848", nacos_ip="10.0.0.1"
        )
        await registration.maintain_registration(settings, ready, stop, interval=0)

    asyncio.run(scenario())
    assert len(clients) == 2
    for client in clients:
        client.deregister_instance.assert_awaited_once()
        client.shutdown.assert_awaited_once()
