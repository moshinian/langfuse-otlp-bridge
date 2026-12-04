"""Discover the cloud auth service in Nacos and validate the user key over the private network."""

import asyncio
import ipaddress
import json
import logging
import random
from contextlib import asynccontextmanager

import httpx
from v2.nacos import ClientConfigBuilder, GRPCConfig, ListInstanceParam, NacosNamingService
from v2.nacos.common.nacos_exception import NacosException

from .config import Settings


class CloudAuthUnavailable(RuntimeError):
    """Discovery or the authentication response cannot establish a decision."""


@asynccontextmanager
async def naming_client(settings: Settings):
    timeout_ms = max(1, int(settings.cloud_auth_timeout * 1000))
    config = (
        ClientConfigBuilder()
        .server_address(settings.nacos_address)
        .namespace_id(settings.nacos_namespace)
        .timeout_ms(timeout_ms)
        .grpc_config(GRPCConfig(grpc_timeout=timeout_ms))
        .log_level(logging.WARNING)
        .load_cache_at_start(False)
        .build()
    )
    # An empty push must invalidate instances that have been removed from Nacos.
    config.set_update_cache_when_empty(True)
    naming = NacosNamingService(config)
    proxy = naming.grpc_client_proxy
    try:
        # Keep ownership even if startup fails; the SDK factory loses this reference.
        async with asyncio.timeout(settings.cloud_auth_timeout):
            await proxy.start()
        yield naming
    finally:
        # SDK 2.0.11 shutdown awaits a synchronous stop() and omits the redo task.
        # Close its native components explicitly until that dependency is upgraded.
        try:
            if proxy.rpc_client is not None:
                await proxy.close_client()
        finally:
            naming.service_info_updater.stop()
            await proxy.redo_service.start_redo_task()
            await proxy.redo_service.close_client()


async def _get_json(client: httpx.AsyncClient, request: httpx.Request, limit: int):
    response = await client.send(request, stream=True, auth=None, follow_redirects=False)
    try:
        if response.status_code != 200:
            raise CloudAuthUnavailable("Unexpected cloud response status")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > limit:
                raise CloudAuthUnavailable("Cloud response exceeds limit")
            body.extend(chunk)
        try:
            return json.loads(body)
        except (ValueError, UnicodeError) as exc:
            raise CloudAuthUnavailable("Invalid cloud response") from exc
    finally:
        await response.aclose()


async def authenticate(
    token: str, client: httpx.AsyncClient, *, settings: Settings, naming: NacosNamingService
) -> bool:
    try:
        async with asyncio.timeout(settings.cloud_auth_timeout):
            instances = await naming.list_instances(
                ListInstanceParam(
                    service_name=settings.cloud_auth_service,
                    group_name=settings.nacos_group,
                    healthy_only=True,
                    subscribe=True,
                )
            )
    except (NacosException, TimeoutError) as exc:
        raise CloudAuthUnavailable("Cloud authentication discovery unavailable") from exc
    try:
        host = random.choice(instances)
        ip = ipaddress.ip_address(host.ip)
        port = int(host.port)
        if not 1 <= port <= 65535:
            raise ValueError("Invalid port")
        endpoint = httpx.URL(scheme="http", host=str(ip), port=port, path=settings.cloud_auth_path)
    except (TypeError, ValueError, IndexError) as exc:
        raise CloudAuthUnavailable("No usable cloud authentication instance") from exc
    # Fresh requests prevent credentials, cookies and default headers from crossing services.
    options = {"timeout": httpx.Timeout(settings.cloud_auth_timeout).as_dict()}
    request = httpx.Request(
        "GET",
        endpoint,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "STTAuthorization": token,
        },
        extensions=options,
    )
    result = await _get_json(client, request, 64)
    if type(result) is not bool:
        raise CloudAuthUnavailable("Authentication response must be a boolean")
    return result
