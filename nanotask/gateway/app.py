"""Minimal isolated aiohttp application for `nanotask gateway` (zero workspace/file/PTY routes)."""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import hmac
import json
from typing import Any

from aiohttp import web

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import ProviderError
from nanotask.gateway.router import (
    GatewayAuthError,
    GatewayForbiddenError,
    GatewayModelNotFoundError,
    GatewayRateLimitError,
    GatewayRouter,
)
from nanotask.providers import decode_complete_request, encode_provider_response

_LOOPBACK_REMOTES = frozenset({"127.0.0.1", "::1", "localhost"})


def _extract_bearer(request: web.Request) -> str:
    auth = request.headers.get("Authorization", "")
    return auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""


def _sse_frame(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def _error_status_and_retry(exc: Exception) -> tuple[int, bool]:
    if isinstance(exc, GatewayForbiddenError):
        return 403, False
    if isinstance(exc, GatewayModelNotFoundError):
        return 404, False
    if isinstance(exc, GatewayRateLimitError):
        return 429, True
    if isinstance(exc, ProviderError):
        return exc.status_code or 502, exc.retryable
    return 500, False


async def _handle_complete(router: GatewayRouter, request: web.Request) -> web.StreamResponse:
    try:
        client = router.authenticate(_extract_bearer(request))
    except GatewayAuthError as exc:
        return web.json_response({"error": {"message": str(exc)}}, status=401)

    try:
        raw = await request.json()
        if not isinstance(raw, dict):
            raise ValueError("JSON body must be an object")
        parsed = decode_complete_request(raw)
    except Exception as exc:
        return web.json_response({"error": {"message": f"invalid request: {exc}"}}, status=400)

    if not any(fnmatch.fnmatchcase(parsed["model"], pat) for pat in client.allowed_models):
        return web.json_response(
            {"error": {"message": f"user {client.user!r} is not allowed to use model {parsed['model']!r}"}},
            status=403,
        )

    resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
    cancel = CancellationToken()
    write_lock = asyncio.Lock()
    prepared = False

    async def send_event(event: str, payload: dict[str, Any]) -> None:
        nonlocal prepared
        async with write_lock:
            if not prepared:
                await resp.prepare(request)
                prepared = True
            try:
                await resp.write(_sse_frame(event, payload))
            except (ConnectionResetError, RuntimeError):
                cancel.cancel("client disconnected")

    try:
        result = await router.complete_for(
            client,
            model=parsed["model"],
            system_prompt=parsed["system_prompt"],
            messages=parsed["messages"],
            tools=parsed["tools"],
            ephemeral_tail=parsed["ephemeral_tail"],
            cache_key=parsed["cache_key"],
            reasoning_effort=parsed["reasoning_effort"],
            on_delta=lambda txt: send_event("delta", {"text": txt}),
            on_thought=lambda txt: send_event("thought", {"text": txt}),
            cancel=cancel,
        )
        await send_event("response", encode_provider_response(result))
    except Exception as exc:
        status, retryable = _error_status_and_retry(exc)
        if not prepared:
            return web.json_response({"error": {"message": str(exc)}}, status=status)
        await send_event("error", {"message": str(exc), "status_code": status, "retryable": retryable})
    finally:
        if prepared:
            with contextlib.suppress(Exception):
                await resp.write_eof()
    return resp


def create_gateway_app(router: GatewayRouter) -> web.Application:
    """Create a pure LLM-only aiohttp app with strict fail-closed auth and zero host workspace access."""
    app = web.Application(client_max_size=32 * 1024 * 1024)

    async def health(_request: web.Request) -> web.Response:
        return web.json_response({
            "status": "ok",
            "service": "nanotask-gateway",
            "upstreams": [u.id for u in router.config.upstreams],
        })

    async def list_models(request: web.Request) -> web.Response:
        try:
            client = router.authenticate(_extract_bearer(request))
        except GatewayAuthError as exc:
            return web.json_response({"error": {"message": str(exc)}}, status=401)
        force = request.query.get("refresh") in {"1", "true"}
        models = await router.list_models_for(client, force_refresh=force)
        return web.json_response({"object": "list", "data": models})

    async def complete(request: web.Request) -> web.StreamResponse:
        return await _handle_complete(router, request)

    async def admin_usage(request: web.Request) -> web.Response:
        if router.admin_token:
            tok = _extract_bearer(request)
            if not tok or not hmac.compare_digest(tok, router.admin_token):
                return web.json_response({"error": {"message": "unauthorized"}}, status=401)
        elif (request.remote or "") not in _LOOPBACK_REMOTES:
            return web.json_response(
                {"error": {"message": "admin_token required for non-loopback /admin/usage"}},
                status=403,
            )
        return web.json_response(router.usage_summary())

    async def on_cleanup(_app: web.Application) -> None:
        await router.close()

    app.router.add_get("/health", health)
    app.router.add_get("/v1/models", list_models)
    app.router.add_post("/v1/nanotask/complete", complete)
    app.router.add_get("/admin/usage", admin_usage)
    app.on_cleanup.append(on_cleanup)
    return app
