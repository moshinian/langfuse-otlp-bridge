"""Authenticate OTLP requests against the private cloud service before forwarding bytes."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial

import httpx
from fastapi import FastAPI, Request
from google.protobuf.json_format import MessageToJson
from google.rpc.status_pb2 import Status
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response

from .cloud_auth import CloudAuthUnavailable
from .cloud_auth import authenticate as cloud_authenticate
from .config import Settings
from .forwarder import forward
from .langfuse_io import adapt_trace_request
from .registration import maintain_registration

logger = logging.getLogger(__name__)
Authenticator = Callable[[str, httpx.AsyncClient], Awaitable[bool]]


def _error(request: Request, status: int, message: str) -> Response:
    codes = {400: 3, 401: 16, 413: 8, 415: 3, 502: 14, 503: 14, 504: 4}
    payload = Status(code=codes[status], message=message)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() == (
        "application/x-protobuf"
    ):
        return Response(payload.SerializeToString(), status, media_type="application/x-protobuf")
    return Response(MessageToJson(payload), status, media_type="application/json")


def create_app(
    settings: Settings | None = None,
    *,
    authenticate: Authenticator | None = None,
    client: httpx.AsyncClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if authenticate is None and settings.cloud_auth_service:
        authenticate = partial(cloud_authenticate, settings=settings)
    slots = asyncio.Semaphore(settings.max_in_flight)

    async def ready() -> bool:
        if authenticate is None:
            return False
        try:
            async with asyncio.timeout(3):
                response = await app.state.client.get(settings.collector_health_url, timeout=2)
            return response.status_code == 200
        except (httpx.HTTPError, TimeoutError):
            return False

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with client or httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=settings.request_timeout,
            limits=httpx.Limits(max_connections=settings.max_in_flight + 2),
        ) as active_client:
            app.state.client = active_client
            stop = asyncio.Event()
            registration = asyncio.create_task(maintain_registration(settings, ready, stop))
            try:
                yield
            finally:
                stop.set()
                await registration

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        if not await ready():
            return JSONResponse({"status": "not_ready"}, status_code=503)
        return {"status": "ok"}

    @app.post("/v1/traces")
    async def traces(request: Request):
        tokens = request.headers.getlist("sttauthorization")
        if (
            len(tokens) != 1
            or not tokens[0].strip()
            or tokens[0] != tokens[0].strip()
            or len(tokens[0]) > 8192
            or any(not 32 <= ord(char) < 127 for char in tokens[0])
        ):
            return _error(request, 401, "STTAuthorization is required and must be valid ASCII")
        content_type = request.headers.get("content-type", "")
        if content_type.split(";", 1)[0].strip().lower() not in {
            "application/json",
            "application/x-protobuf",
        }:
            return _error(request, 415, "Expected OTLP JSON or protobuf")
        if request.headers.get("content-encoding", "identity").lower() != "identity":
            return _error(request, 415, "Compressed requests are not supported yet")
        try:
            length = (
                int(request.headers["content-length"]) if "content-length" in request.headers else 0
            )
        except ValueError:
            return _error(request, 400, "Invalid Content-Length")
        if length < 0:
            return _error(request, 400, "Invalid Content-Length")
        if length > settings.max_request_bytes:
            return _error(request, 413, "Request exceeds size limit")
        if authenticate is None:
            return _error(request, 503, "Cloud authentication is not connected")
        if slots.locked():
            return _error(request, 503, "Receiver is busy")
        async with slots:
            try:
                async with asyncio.timeout(settings.request_timeout):
                    try:
                        accepted = await authenticate(tokens[0], app.state.client)
                    except (httpx.HTTPError, CloudAuthUnavailable) as exc:
                        logger.warning(
                            "Cloud authentication unavailable type=%s", type(exc).__name__
                        )
                        return _error(request, 503, "Cloud authentication unavailable")
                    if accepted is not True:
                        return _error(request, 401, "Invalid user credential")
                    body = bytearray()
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > settings.max_request_bytes:
                            return _error(request, 413, "Request exceeds size limit")
                        body.extend(chunk)
                    adapted = adapt_trace_request(bytes(body), content_type)
                    if len(adapted) > settings.max_request_bytes:
                        return _error(request, 413, "Adapted request exceeds size limit")
                    return await forward(
                        app.state.client, settings.collector_endpoint, content_type, adapted
                    )
            except httpx.TimeoutException:
                return _error(request, 504, "Collector timed out")
            except httpx.HTTPError as exc:
                logger.warning("Collector unavailable type=%s", type(exc).__name__)
                return _error(request, 502, "Collector unavailable")
            except TimeoutError:
                return _error(request, 503, "Request timed out")
            except ClientDisconnect:
                return _error(request, 400, "Request interrupted")

    return app
