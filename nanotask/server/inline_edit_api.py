"""Streaming Ctrl+K inline code edit endpoint using the configured LLM provider."""

from __future__ import annotations

import json
from typing import Any

from aiohttp import web

from nanotask.core import Message, ProviderError
from nanotask.providers import create_provider
from nanotask.server.hub import ControlPlaneHub

_INLINE_EDIT_SYSTEM = (
    "You are a surgical inline code editor. "
    "Return ONLY the replacement code for the selected region (or full file if no selection was given). "
    "Do NOT wrap your output in markdown code fences or add explanations."
)


def register_inline_edit_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    app.add_routes([web.post("/api/ai/inline-edit", _make_inline_edit_handler(hub))])


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            return "\n".join(lines[1:-1])
    return text


def _make_inline_edit_handler(hub: ControlPlaneHub) -> Any:
    async def inline_edit(request: web.Request) -> web.StreamResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        path = str(body.get("path", "")).strip()
        instruction = str(body.get("instruction", "")).strip()
        content = body.get("content")
        selection = body.get("selection")
        if not path or not instruction or not isinstance(content, str):
            return web.json_response(
                {"error": "path, instruction, and string content are required"}, status=400
            )

        start_line = int(body.get("start_line") or 1)
        end_line = int(body.get("end_line") or len(content.splitlines()))
        target_code = selection if isinstance(selection, str) and selection else content

        user_msg = (
            f"File: {path}\n"
            f"Lines: {start_line}-{end_line}\n"
            f"Instruction: {instruction}\n\n"
            f"Full file context:\n{content[:24_000]}\n\n"
            f"Target code to replace (lines {start_line}-{end_line}):\n{target_code}"
        )

        p = hub._settings.provider
        provider = create_provider(
            kind=p.kind,
            model=p.model,
            base_url=p.base_url,
            api_key=hub._provider_key,
            api_surface=p.api_surface,
            reasoning_effort="low" if p.reasoning_effort == "off" else p.reasoning_effort,
        )

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
            },
        )
        await resp.prepare(request)

        async def _send_event(payload: dict[str, Any]) -> None:
            line = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()
            await resp.write(line)

        try:
            result = await provider.complete(
                _INLINE_EDIT_SYSTEM,
                [Message.user(user_msg)],
                [],
                on_delta=lambda delta: _send_event({"delta": delta}),
            )
            final_text = _strip_code_fence(result.text)
            await _send_event({"done": True, "text": final_text})
        except ProviderError as exc:
            await _send_event({"error": str(exc)})
        finally:
            await provider.close()

        await resp.write_eof()
        return resp

    return inline_edit
