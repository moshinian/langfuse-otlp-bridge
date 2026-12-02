"""Single-process registration, gated by readiness; SDK owns ephemeral renewal."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .config import Settings

logger = logging.getLogger(__name__)


async def _create_client(settings: Settings) -> Any:
    from v2.nacos import ClientConfigBuilder, NacosNamingService

    config = (
        ClientConfigBuilder()
        .server_address(settings.nacos_address)
        .namespace_id(settings.nacos_namespace)
        .build()
    )
    return await NacosNamingService.create_naming_service(config)


async def _close(client: Any, parameters: dict) -> None:
    from v2.nacos import DeregisterInstanceParam

    try:
        result = await asyncio.wait_for(
            client.deregister_instance(DeregisterInstanceParam(**parameters)), timeout=5
        )
        if result is not True:
            logger.warning("Nacos deregistration returned unsuccessful result")
    except Exception as exc:
        logger.warning("Nacos deregistration failed type=%s", type(exc).__name__)
    finally:
        try:
            await asyncio.wait_for(client.shutdown(), timeout=5)
        except Exception as exc:
            logger.warning("Nacos shutdown failed type=%s", type(exc).__name__)


async def maintain_registration(
    settings: Settings,
    ready: Callable[[], Awaitable[bool]],
    stop: asyncio.Event,
    *,
    interval: float = 5,
) -> None:
    if not settings.nacos_enabled:
        return
    parameters = dict(
        service_name=settings.nacos_service_name,
        group_name=settings.nacos_group,
        ip=settings.nacos_ip,
        port=settings.nacos_port,
    )
    client = None
    try:
        while not stop.is_set():
            try:
                healthy = await asyncio.wait_for(ready(), timeout=5)
                if healthy and client is None and not stop.is_set():
                    from v2.nacos import RegisterInstanceParam

                    client = await asyncio.wait_for(_create_client(settings), timeout=10)
                    result = await asyncio.wait_for(
                        client.register_instance(RegisterInstanceParam(**parameters)), timeout=10
                    )
                    if result is not True:
                        raise RuntimeError("Nacos registration unsuccessful")
                elif not healthy and client is not None:
                    await _close(client, parameters)
                    client = None
            except Exception as exc:
                logger.warning("Nacos registration unavailable type=%s", type(exc).__name__)
                if client is not None:
                    await _close(client, parameters)
                    client = None
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass
    finally:
        if client is not None:
            await _close(client, parameters)
