"""Async NDJSON JSON-RPC 2.0 transport over managed stdio subprocesses."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from nanotask.acp.protocol import AcpError
from nanotask.platform import ManagedProcess, decode_output, spawn_managed_process

RequestHandler = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
NotificationHandler = Callable[[str, dict[str, Any]], Awaitable[None]]


_STDIO_STREAM_LIMIT = 16 * 1024 * 1024
_MAX_LINE_BYTES = 64 * 1024 * 1024
_READ_CHUNK_BYTES = 65536


async def _iter_lines(
    stream: asyncio.StreamReader, *, max_bytes: int = _MAX_LINE_BYTES
) -> AsyncIterator[bytes]:
    """Yield newline-delimited frames without StreamReader.readline()'s 64 KiB cap."""
    buf = bytearray()
    while True:
        chunk = await stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            if buf:
                yield bytes(buf)
            break
        buf.extend(chunk)
        while True:
            nl = buf.find(b"\n")
            if nl < 0:
                if len(buf) > max_bytes:
                    raise ValueError(f"NDJSON frame exceeded max line limit ({max_bytes} bytes)")
                break
            yield bytes(buf[:nl])
            del buf[: nl + 1]


class StdioJsonRpcTransport:
    """Bidirectional line-delimited JSON-RPC 2.0 client over subprocess stdin/stdout."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | None = None,
        on_request: RequestHandler | None = None,
        on_notification: NotificationHandler | None = None,
        stderr_lines: int = 200,
    ) -> None:
        self._command = tuple(command)
        self._cwd = cwd
        self._env = dict(env or {})
        self._on_request = on_request
        self._on_notification = on_notification
        self._stderr: deque[str] = deque(maxlen=stderr_lines)
        self._managed: ManagedProcess | None = None
        self._write_lock = asyncio.Lock()
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 1
        self._reader_tasks: list[asyncio.Task[None]] = []
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._closed = False

    @property
    def is_alive(self) -> bool:
        return (
            not self._closed
            and self._managed is not None
            and self._managed.process.returncode is None
        )

    @property
    def recent_stderr(self) -> str:
        return "\n".join(self._stderr)

    async def start(self) -> None:
        if self._managed is not None:
            return
        self._managed = await spawn_managed_process(
            self._command,
            cwd=self._cwd,
            env=self._env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_STDIO_STREAM_LIMIT,
        )
        self._reader_tasks = [
            asyncio.create_task(self._read_stdout(), name="acp-stdout"),
            asyncio.create_task(self._read_stderr(), name="acp-stderr"),
        ]

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
    ) -> Any:
        if not self.is_alive or self._managed is None:
            raise AcpError(f"ACP transport is not running (stderr: {self.recent_stderr[-400:]})")
        req_id = self._next_id
        self._next_id += 1
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await self._send_json(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            )
            return await asyncio.wait_for(fut, timeout=timeout if timeout > 0 else None)
        except TimeoutError as exc:
            raise AcpError(
                f"ACP request {method!r} timed out after {timeout:.1f}s",
                retryable=True,
            ) from exc
        finally:
            self._pending.pop(req_id, None)

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.is_alive:
            raise AcpError("ACP transport is not running")
        await self._send_json({"jsonrpc": "2.0", "method": method, "params": params or {}})

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._managed is None or self._managed.process.stdin is None:
            raise AcpError("ACP stdin is unavailable")
        line = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            self._managed.process.stdin.write(line)
            await self._managed.process.stdin.drain()

    async def _read_stdout(self) -> None:
        assert self._managed is not None and self._managed.process.stdout is not None
        stream = self._managed.process.stdout
        try:
            async for raw in _iter_lines(stream):
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    self._stderr.append(f"[non-json stdout] {text[:300]}")
                    continue
                if isinstance(msg, dict):
                    await self._dispatch(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail_pending(AcpError(f"ACP stdout reader failed: {exc}", retryable=True))
        finally:
            code = self._managed.process.returncode
            tail = self.recent_stderr[-400:]
            msg_text = f"ACP process exited (code={code})"
            if tail:
                msg_text = f"{msg_text}: {tail}"
            self._fail_pending(AcpError(msg_text, retryable=False))

    async def _read_stderr(self) -> None:
        assert self._managed is not None and self._managed.process.stderr is not None
        stream = self._managed.process.stderr
        try:
            async for raw in _iter_lines(stream):
                line = decode_output(raw).rstrip()
                if line:
                    self._stderr.append(line)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _dispatch(self, msg: dict[str, Any]) -> None:
        has_id = "id" in msg and msg["id"] is not None
        if has_id and ("result" in msg or "error" in msg):
            self._resolve_response(msg)
            return
        method = str(msg.get("method", ""))
        raw_params = msg.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}
        if has_id and method:
            task = asyncio.create_task(self._handle_incoming_request(msg["id"], method, params))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
            return
        if method and self._on_notification is not None:
            await self._on_notification(method, params)

    def _resolve_response(self, msg: dict[str, Any]) -> None:
        req_id = msg.get("id")
        if not isinstance(req_id, int):
            return
        fut = self._pending.get(req_id)
        if fut is None or fut.done():
            return
        if "error" in msg and msg["error"] is not None:
            err = msg["error"] if isinstance(msg["error"], dict) else {"message": str(msg["error"])}
            code = err.get("code")
            fut.set_exception(
                AcpError(
                    str(err.get("message", "ACP error")),
                    code=int(code) if isinstance(code, int) else None,
                    data=err.get("data"),
                )
            )
            return
        fut.set_result(msg.get("result"))

    async def _handle_incoming_request(
        self, req_id: Any, method: str, params: dict[str, Any]
    ) -> None:
        if self._on_request is None:
            await self._send_error(req_id, -32601, f"Unsupported ACP client method: {method}")
            return
        try:
            result = await self._on_request(method, params)
            await self._send_json({"jsonrpc": "2.0", "id": req_id, "result": result})
        except AcpError as exc:
            await self._send_error(req_id, exc.code or -32000, str(exc), exc.data)
        except Exception as exc:
            await self._send_error(req_id, -32603, str(exc))

    async def _send_error(
        self, req_id: Any, code: int, message: str, data: Any = None
    ) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        with contextlib.suppress(Exception):
            await self._send_json({"jsonrpc": "2.0", "id": req_id, "error": err})

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)

    async def close(self) -> None:
        self._closed = True
        self._fail_pending(AcpError("ACP transport closed"))
        for task in (*self._bg_tasks, *self._reader_tasks):
            if not task.done():
                task.cancel()
        if self._bg_tasks or self._reader_tasks:
            await asyncio.gather(*self._bg_tasks, *self._reader_tasks, return_exceptions=True)
        self._bg_tasks.clear()
        self._reader_tasks.clear()
        if self._managed is not None:
            managed, self._managed = self._managed, None
            await managed.terminate_tree()
