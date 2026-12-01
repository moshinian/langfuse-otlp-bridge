"""Forward bounded OTLP bytes; never copy inbound authentication headers."""

import httpx
from starlette.responses import Response

MAX_RESPONSE_BYTES = 4 * 1024 * 1024


async def forward(
    client: httpx.AsyncClient, endpoint: str, content_type: str, body: bytes
) -> Response:
    # A fresh Request also excludes cookies/default headers set by a cloud call
    # on the shared client, while retaining its connection pool and timeouts.
    request = httpx.Request(
        "POST",
        endpoint,
        content=body,
        headers={"Content-Type": content_type, "Accept-Encoding": "identity"},
    )
    upstream = await client.send(request, stream=True, auth=None, follow_redirects=False)
    try:
        data = bytearray()
        async for chunk in upstream.aiter_raw():
            if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                raise httpx.RemoteProtocolError("Collector response exceeds limit")
            data.extend(chunk)
        headers = {
            key: upstream.headers[key]
            for key in ("content-type", "content-encoding", "retry-after")
            if key in upstream.headers
        }
        return Response(bytes(data), status_code=upstream.status_code, headers=headers)
    finally:
        await upstream.aclose()
