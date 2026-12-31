"""Background process table with streaming log files and byte-offset paging."""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nanotask.core import new_id, utc_now_iso
from nanotask.platform import (
    ManagedProcess,
    decode_stream_chunk,
    format_command,
    spawn_managed_process,
)

_MAX_SCROLLBACK_CHARS = 200_000
_SUBSCRIBER_QUEUE_MAX = 256
_MAX_FINISHED_BG_JOBS = 50


class OutputStreamBroker:
    """Event-driven Pub/Sub output buffer for live terminal streaming (zero polling)."""

    def __init__(self, *, max_chars: int = _MAX_SCROLLBACK_CHARS) -> None:
        self._max_chars = max_chars
        self._scrollback = ""
        self._subscribers: dict[int, asyncio.Queue[str | None]] = {}
        self._next_sub_id = 1
        self._closed = False
        self._status = "running"
        self._exit_code: int | None = None

    @property
    def scrollback(self) -> str:
        return self._scrollback

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    def _push_queue(self, queue: asyncio.Queue[str | None], item: str | None) -> None:
        if queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(item)

    def publish(self, chunk: str) -> None:
        if not chunk:
            return
        combined = self._scrollback + chunk
        if len(combined) > self._max_chars:
            combined = combined[-self._max_chars :]
        self._scrollback = combined
        for queue in list(self._subscribers.values()):
            self._push_queue(queue, chunk)

    def close(self, status: str, exit_code: int | None, *, trailer: str = "") -> None:
        if self._closed:
            return
        if trailer:
            self.publish(trailer)
        self._closed = True
        self._status = status
        self._exit_code = exit_code
        for queue in list(self._subscribers.values()):
            self._push_queue(queue, None)

    def subscribe(self) -> tuple[int, str, asyncio.Queue[str | None], bool, int | None]:
        sub_id = self._next_sub_id
        self._next_sub_id += 1
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_MAX)
        if not self._closed:
            self._subscribers[sub_id] = queue
        return sub_id, self._scrollback, queue, self._closed, self._exit_code

    def unsubscribe(self, sub_id: int) -> None:
        self._subscribers.pop(sub_id, None)


@dataclass(slots=True)
class BackgroundJob:
    id: str
    command: str
    cwd: str
    log_path: Path
    pid: int
    started_at: str
    status: str = "running"
    exit_code: int | None = None
    read_offset: int = 0
    encoding: str | None = None
    stream: OutputStreamBroker = field(default_factory=OutputStreamBroker, repr=False)
    _managed: ManagedProcess | None = field(default=None, repr=False)
    _watcher: asyncio.Task[None] | None = field(default=None, repr=False)
    _started_mono: float = field(default_factory=time.monotonic, repr=False)

    def snapshot(self) -> dict[str, Any]:
        return {
            "process_id": self.id,
            "command": self.command,
            "cwd": self.cwd,
            "pid": self.pid,
            "status": self.status,
            "exit_code": self.exit_code,
            "elapsed_seconds": round(time.monotonic() - self._started_mono, 1),
            "output_bytes": self.log_path.stat().st_size if self.log_path.exists() else 0,
        }


@dataclass(slots=True)
class ForegroundTask:
    id: str
    command: str
    cwd: str
    started_at: str
    status: str = "running"
    exit_code: int | None = None
    output: str = ""
    stream: OutputStreamBroker = field(default_factory=OutputStreamBroker, repr=False)
    _streamed: bool = field(default=False, repr=False)
    _started_mono: float = field(default_factory=time.monotonic, repr=False)
    _finished_mono: float | None = field(default=None, repr=False)

    def snapshot(self) -> dict[str, Any]:
        end = self._finished_mono if self._finished_mono is not None else time.monotonic()
        return {
            "process_id": self.id,
            "kind": "agent_exec",
            "command": self.command,
            "cwd": self.cwd,
            "pid": 0,
            "status": self.status,
            "exit_code": self.exit_code,
            "elapsed_seconds": round(end - self._started_mono, 1),
            "output_bytes": len(self.output.encode("utf-8", errors="ignore")),
        }


class BackgroundProcessManager:
    """Manages detached local background processes & observable agent shell tasks."""

    def __init__(self, logs_dir: str | Path) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, BackgroundJob] = {}
        self._fg_tasks: dict[str, ForegroundTask] = {}

    async def start(self, command: str | list[str], *, cwd: Path) -> BackgroundJob:
        proc_id = new_id("proc")
        log_path = self.logs_dir / f"{proc_id}.log"
        log_fh = log_path.open("wb")
        managed = await spawn_managed_process(
            command,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        job = BackgroundJob(
            id=proc_id,
            command=format_command(command),
            cwd=str(cwd),
            log_path=log_path,
            pid=managed.pid,
            started_at=utc_now_iso(),
            _managed=managed,
        )
        job.stream.publish(
            f"\x1b[90m$ {job.command}  (pid {job.pid}, cwd {job.cwd})\x1b[0m\n"
        )

        async def _watch() -> None:
            pending = b""
            encoding: str | None = None
            try:
                stdout = managed.process.stdout
                if stdout is not None:
                    while True:
                        chunk = await stdout.read(4096)
                        if not chunk:
                            break
                        log_fh.write(chunk)
                        log_fh.flush()
                        pending += chunk
                        text, consumed, encoding = decode_stream_chunk(
                            pending, final=False, encoding=encoding
                        )
                        pending = pending[consumed:]
                        if text:
                            job.stream.publish(text)
                if pending:
                    text, _, encoding = decode_stream_chunk(pending, final=True, encoding=encoding)
                    if text:
                        job.stream.publish(text)
                rc = await managed.process.wait()
                job.exit_code = rc
                if job.status == "running":
                    job.status = "exited"
            finally:
                log_fh.close()
                if managed.job is not None:
                    managed.job.close()
                job.stream.close(
                    job.status,
                    job.exit_code,
                    trailer=f"\n\x1b[90m[background process {job.status}, exit_code={job.exit_code}]\x1b[0m\n",
                )
                self._prune_finished_jobs()

        job._watcher = asyncio.create_task(_watch())
        self._jobs[proc_id] = job
        self._prune_finished_jobs()
        return job

    def _prune_finished_jobs(self) -> None:
        finished_ids = [pid for pid, j in self._jobs.items() if j.status != "running"]
        excess = len(finished_ids) - _MAX_FINISHED_BG_JOBS
        for pid in finished_ids[: max(0, excess)]:
            old = self._jobs.pop(pid, None)
            if old is not None:
                with contextlib.suppress(OSError):
                    old.log_path.unlink(missing_ok=True)

    def list_jobs(self) -> list[dict[str, Any]]:
        return [job.snapshot() for job in self._jobs.values()]

    def list_all_tasks(self) -> list[dict[str, Any]]:
        """List both background jobs and recent foreground agent shell executions."""
        bg = [{**job.snapshot(), "kind": "agent_bg"} for job in self._jobs.values()]
        fg = [task.snapshot() for task in self._fg_tasks.values()]
        return [*bg, *fg]

    def record_foreground_start(self, command: str, *, cwd: str) -> str:
        task_id = new_id("exec")
        header = f"$ {command}\n"
        stream = OutputStreamBroker()
        stream.publish(header)
        self._fg_tasks[task_id] = ForegroundTask(
            id=task_id,
            command=command,
            cwd=cwd,
            started_at=utc_now_iso(),
            output=header,
            stream=stream,
        )
        # Keep the last 40 foreground tasks bounded in memory.
        while len(self._fg_tasks) > 40:
            oldest = next(iter(self._fg_tasks))
            if self._fg_tasks[oldest].status == "running":
                break
            self._fg_tasks.pop(oldest, None)
        return task_id

    def record_foreground_output(self, task_id: str, chunk: str) -> None:
        task = self._fg_tasks.get(task_id)
        if task is None or not chunk:
            return
        task._streamed = True
        task.stream.publish(chunk)
        combined = task.output + chunk
        if len(combined) > _MAX_SCROLLBACK_CHARS:
            combined = combined[-_MAX_SCROLLBACK_CHARS:]
        task.output = combined

    def record_foreground_finish(
        self,
        task_id: str,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool = False,
    ) -> None:
        task = self._fg_tasks.get(task_id)
        if task is None:
            return
        task.exit_code = exit_code
        task.status = "timeout" if timed_out else ("exited" if exit_code == 0 else "failed")
        task._finished_mono = time.monotonic()
        if not task._streamed:
            extra: list[str] = []
            if stdout:
                extra.append(stdout if stdout.endswith("\n") else stdout + "\n")
            if stderr:
                extra.append(stderr if stderr.endswith("\n") else stderr + "\n")
            body = "".join(extra)
            if body:
                task.stream.publish(body)
                task.output += body
        elif task.output and not task.output.endswith("\n"):
            task.stream.publish("\n")
            task.output += "\n"
        trailer = f"\n[process exited with code {exit_code}]\n"
        task.output += trailer
        if len(task.output) > _MAX_SCROLLBACK_CHARS:
            task.output = task.output[-_MAX_SCROLLBACK_CHARS:]
        task.stream.close(task.status, exit_code, trailer=trailer)

    def get_foreground_task(self, task_id: str) -> ForegroundTask | None:
        return self._fg_tasks.get(task_id)

    def get_job(self, process_id: str) -> BackgroundJob | None:
        return self._jobs.get(process_id)

    def read_output(self, process_id: str, *, max_bytes: int = 16_384, reset: bool = False) -> dict[str, Any]:
        job = self._jobs.get(process_id)
        if job is None:
            raise KeyError(f"unknown process_id: {process_id}")
        if reset:
            job.read_offset = 0
        if not job.log_path.exists():
            return {"status": job.status, "exit_code": job.exit_code, "output": "", "offset": job.read_offset}
        with job.log_path.open("rb") as fh:
            fh.seek(job.read_offset)
            chunk = fh.read(max_bytes)
        final = job.status != "running" and len(chunk) < max_bytes
        text, consumed, enc = decode_stream_chunk(chunk, final=final, encoding=job.encoding)
        job.read_offset += consumed
        job.encoding = enc
        return {
            "status": job.status,
            "exit_code": job.exit_code,
            "output": text,
            "offset": job.read_offset,
        }

    def dismiss_task(self, task_id: str) -> bool:
        """Remove a finished foreground task or exited background job from the observable list."""
        if task_id in self._fg_tasks:
            self._fg_tasks.pop(task_id, None)
            return True
        job = self._jobs.get(task_id)
        if job is not None and job.status != "running":
            self._jobs.pop(task_id, None)
            with contextlib.suppress(OSError):
                job.log_path.unlink(missing_ok=True)
            return True
        return False

    def clear_finished(self) -> int:
        """Remove all non-running foreground tasks and exited background jobs."""
        removed = 0
        for tid in [k for k, v in self._fg_tasks.items() if v.status != "running"]:
            self._fg_tasks.pop(tid, None)
            removed += 1
        for pid in [k for k, v in self._jobs.items() if v.status != "running"]:
            old = self._jobs.pop(pid, None)
            if old is not None:
                with contextlib.suppress(OSError):
                    old.log_path.unlink(missing_ok=True)
            removed += 1
        return removed

    async def kill(self, process_id: str) -> dict[str, Any]:
        job = self._jobs.get(process_id)
        if job is None:
            raise KeyError(f"unknown process_id: {process_id}")
        job.status = "killed"
        if job._managed is not None:
            await job._managed.terminate_tree()
        if job._watcher is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await job._watcher
        return job.snapshot()

    async def close(self) -> None:
        for proc_id in list(self._jobs.keys()):
            job = self._jobs[proc_id]
            if job.status == "running":
                await self.kill(proc_id)
