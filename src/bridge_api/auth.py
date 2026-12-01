"""Discover the cloud auth service in Nacos and validate the user key over the private network."""

import ipaddress
import json
import random

import httpx

from .config import Settings


class CloudAuthUnavailable(RuntimeError):
    """Discovery or the authentication response cannot establish a decision."""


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


async def authenticate(token: str, client: httpx.AsyncClient, *, settings: Settings) -> bool:
    # Fresh requests prevent credentials, cookies and default headers from crossing services.
    options = {"timeout": httpx.Timeout(settings.cloud_auth_timeout).as_dict()}
    discovery = httpx.Request(
        "GET",
        f"http://{settings.nacos_address}/nacos/v1/ns/instance/list",
        params={
            "serviceName": settings.cloud_auth_service,
            "namespaceId": settings.nacos_namespace,
            "groupName": settings.nacos_group,
            "healthyOnly": "true",
        },
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        extensions=options,
    )
    data = await _get_json(client, discovery, 64 * 1024)
    try:
        hosts = [
            host
            for host in data["hosts"]
            if host.get("healthy") is True
            and host.get("enabled") is True
            and host.get("weight", 1) > 0
        ]
        host = random.choice(hosts)
        ip = ipaddress.ip_address(host["ip"])
        port = int(host["port"])
        if not 1 <= port <= 65535:
            raise ValueError("Invalid port")
        endpoint = httpx.URL(scheme="http", host=str(ip), port=port, path=settings.cloud_auth_path)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise CloudAuthUnavailable("No usable cloud authentication instance") from exc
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
