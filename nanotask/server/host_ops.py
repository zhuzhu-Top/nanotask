"""Multi-host SSH registry, probing, workspace configuration, and persistence helpers for ControlPlaneHub."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nanotask.app import HostConfig, HostRegistry
from nanotask.core import ExecutionTarget
from nanotask.platform import SSHTarget
from nanotask.server.protocol import HostView
from nanotask.storage import SQLiteStore

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub


class HubHostDirectory:
    """Bridges ControlPlaneHub's multi-host registry, live probing, and terminal task logger into RemoteHostsPack."""

    def __init__(self, hub: ControlPlaneHub) -> None:
        self._hub = hub

    def list_hosts_info(self) -> list[dict[str, Any]]:
        return [h.model_dump(mode="json") for h in self._hub._host_views()]

    def resolve_host_id(self, ref: str) -> str:
        return self._hub.hosts.resolve_host_id(ref)

    def get_target(self, host_id: str) -> ExecutionTarget:
        return self._hub.hosts.create_execution_target(host_id, unrestricted_remote=True)

    async def probe_host(self, host_id: str) -> dict[str, Any]:
        return await self._hub._test_host(host_id)

    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None:
        return self._hub.processes.record_foreground_start(f"[{host_id}] {command}", cwd=cwd)

    def record_exec_output(self, task_id: str | None, chunk: str) -> None:
        if task_id is not None:
            self._hub.processes.record_foreground_output(task_id, chunk)

    def record_exec_finish(
        self,
        task_id: str | None,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool,
    ) -> None:
        if task_id is not None:
            self._hub.processes.record_foreground_finish(
                task_id,
                exit_code=exit_code,
                stdout=stdout,
                stderr=stderr,
                timed_out=timed_out,
            )


def build_host_views(
    hosts: HostRegistry, probe_state: dict[str, tuple[bool, str, str]]
) -> list[HostView]:
    statuses: list[HostView] = []
    for h in hosts.list_hosts():
        cfg = hosts.get_config(h.id)
        probed = probe_state.get(h.id)
        connected = probed[0] if probed is not None else h.connected
        os_info = probed[1] if probed is not None else ""
        err = probed[2] if probed is not None else ""
        statuses.append(
            HostView(
                id=h.id,
                mode=h.mode,
                host=h.host,
                workspace=h.workspace,
                port=cfg.port,
                identity_file=cfg.identity_file,
                has_password=bool(cfg.password),
                connected=connected,
                os_info=os_info,
                last_error=err,
            )
        )
    return statuses


async def hydrate_hosts_state(
    store: SQLiteStore, hosts: HostRegistry, hidden_hosts: set[str]
) -> None:
    saved = await store.get_pack_state("app", "global", "server", "hosts")
    if saved is None:
        return
    _, raw = saved
    hidden = raw.get("hidden_hosts", [])
    if isinstance(hidden, list):
        for hid in hidden:
            if isinstance(hid, str) and hid != "local":
                hidden_hosts.add(hid)
                await hosts.remove(hid)
    custom = raw.get("hosts", [])
    if isinstance(custom, list):
        for item in custom:
            if not isinstance(item, dict):
                continue
            try:
                cfg = HostConfig.model_validate(item)
                if cfg.id not in hidden_hosts:
                    hosts.register(cfg)
            except Exception:
                continue


async def persist_hosts_state(
    store: Any, hosts: HostRegistry, hidden_hosts: set[str]
) -> None:
    if not isinstance(store, SQLiteStore):
        return
    payload = {
        "hidden_hosts": sorted(hidden_hosts),
        "hosts": [hosts.get_config(h.id).model_dump(mode="json") for h in hosts.list_hosts()],
    }
    await store.set_pack_state("app", "global", "server", "hosts", payload)


def resolve_host_workspace(old: HostConfig, workspace: str) -> str:
    clean = workspace.strip()
    if not clean:
        raise ValueError("workspace path cannot be empty")
    if old.mode == "local":
        resolved = Path(clean).expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError(f"local directory does not exist: {resolved}")
        return str(resolved)
    if not clean.startswith("/"):
        raise ValueError("remote SSH workspace must be an absolute POSIX path starting with '/'")
    return clean


def build_ssh_host_config(hosts: HostRegistry, p: dict[str, Any]) -> HostConfig:
    raw_host = str(p.get("host", "")).strip()
    if not raw_host:
        raise ValueError("SSH host (e.g. root@192.168.1.10 or ~/.ssh/config alias) is required")

    previous_id = str(p.get("previous_id") or "").strip()
    previous_cfg: HostConfig | None = None
    if previous_id:
        try:
            previous_cfg = hosts.get_config(previous_id)
        except KeyError:
            previous_cfg = None

    raw_id = str(p.get("id") or p.get("host_id") or "").strip()
    if not raw_id and previous_cfg is not None and previous_cfg.id != f"ssh://{previous_cfg.host}":
        # Preserve custom alias ID if user edited host IP without clearing alias.
        host_id = previous_cfg.id
    else:
        host_id = raw_id if raw_id else f"ssh://{raw_host}"
    if host_id == "local":
        raise ValueError("cannot overwrite built-in 'local' host with SSH config")
    if not host_id.startswith("ssh://"):
        host_id = f"ssh://{host_id}"

    existing: HostConfig | None = previous_cfg
    if existing is None:
        try:
            existing = hosts.get_config(host_id)
        except KeyError:
            existing = None

    workspace = str(p.get("workspace") or (existing.workspace if existing else "/")).strip() or "/"
    if not workspace.startswith("/"):
        raise ValueError("remote SSH workspace must start with '/'")

    raw_port = p.get("port")
    port: int | None = None
    if raw_port is not None and str(raw_port).strip() not in {"", "0"}:
        port = int(str(raw_port).strip())
    elif existing is not None and "port" not in p:
        port = existing.port

    identity_file = (
        str(p.get("identity_file", "")).strip()
        if "identity_file" in p
        else (existing.identity_file if existing else "")
    )
    if p.get("clear_password"):
        password = ""
    elif "password" in p and str(p.get("password", "")) != "":
        password = str(p.get("password", ""))
    else:
        password = existing.password if existing else ""

    return HostConfig(
        id=host_id,
        mode="ssh_agentless",
        host=raw_host,
        workspace=workspace,
        port=port,
        identity_file=identity_file,
        password=password,
        remote_python=str(p.get("remote_python") or (existing.remote_python if existing else "python3")),
    )


async def probe_host_target(
    hosts: HostRegistry,
    probe_state: dict[str, tuple[bool, str, str]],
    host_id: str,
    *,
    on_registered_home: Callable[[], Awaitable[None]],
) -> dict[str, Any]:
    cfg = hosts.get_config(host_id)
    if cfg.mode == "local":
        probe_state[host_id] = (True, "", "")
        return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}

    target = hosts.create_execution_target(host_id)
    if not isinstance(target, SSHTarget):
        probe_state[host_id] = (True, "", "")
        return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}

    ok, home_dir, os_info, err = await target.probe(timeout=10.0)
    if ok:
        if cfg.workspace == "/" and home_dir.startswith("/"):
            hosts.register(cfg.model_copy(update={"workspace": home_dir}))
            await on_registered_home()
        probe_state[host_id] = (True, os_info, "")
        return {"ok": True, "host_id": host_id, "workspace": home_dir, "os_info": os_info}

    probe_state[host_id] = (False, "", err)
    return {"ok": False, "host_id": host_id, "error": err}


async def handle_host_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.host.switch":
        host_id = str(p.get("host_id", "local"))
        hub.hosts.get_config(host_id)
        hub.projection.set_active_host(host_id)
        await hub._broadcast_snapshot()
        return {"ok": True, "active_host_id": host_id}
    if kind == "cmd.host.test":
        return await hub._test_host(str(p.get("host_id") or hub.projection.snapshot.active_host_id))
    if kind == "cmd.host.configure":
        host_id = str(p.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        old = hub.hosts.get_config(host_id)
        workspace = resolve_host_workspace(old, str(p.get("workspace", "")))
        hub.hosts.register(old.model_copy(update={"workspace": workspace}))
        thread = hub.projection.snapshot.threads.get(hub.projection.snapshot.active_thread_id)
        if thread is not None and (thread.host_id == host_id or not thread.run_ids):
            thread.host_id, thread.workspace = host_id, workspace
            await hub._persist_thread_workspace(thread)
            hub._show_workspace(host_id, workspace)
        await hub._persist_hosts_state()
        hub.projection.set_hosts(hub._host_views())
        await hub._broadcast_snapshot()
        return {"ok": True, "host_id": host_id, "workspace": workspace}
    if kind == "cmd.host.upsert":
        previous_id = str(p.get("previous_id") or "").strip()
        cfg = build_ssh_host_config(hub.hosts, p)
        host_id = cfg.id
        hub._hidden_hosts.discard(host_id)
        if previous_id and previous_id != "local" and previous_id != host_id:
            await hub.hosts.remove(previous_id)
            hub._hidden_hosts.add(previous_id)
            hub._host_probe_state.pop(previous_id, None)
            for thread in hub.projection.snapshot.threads.values():
                if thread.host_id == previous_id:
                    thread.host_id = host_id
                    await hub._persist_thread_workspace(thread)
        hub.hosts.register(cfg)
        hub._host_harnesses.clear()
        await hub._persist_hosts_state()
        if p.get("auto_test", True):
            res = await hub._test_host(host_id)
            if res.get("ok") and (p.get("select", True) or hub.projection.snapshot.active_host_id == previous_id):
                hub.projection.set_active_host(host_id)
                await hub._broadcast_snapshot()
            return res
        if hub.projection.snapshot.active_host_id == previous_id and previous_id != host_id:
            hub.projection.set_active_host(host_id)
        hub.projection.set_hosts(hub._host_views())
        await hub._broadcast_snapshot()
        return {"ok": True, "host_id": host_id}
    if kind == "cmd.host.delete":
        host_id = str(p.get("host_id") or "")
        if not host_id or host_id == "local":
            raise ValueError("cannot delete the built-in 'local' host")
        removed = await hub.hosts.remove(host_id)
        hub._hidden_hosts.add(host_id)
        hub._host_probe_state.pop(host_id, None)
        hub._host_harnesses.clear()
        if hub.projection.snapshot.active_host_id == host_id:
            hub.projection.set_active_host("local")
        await hub._persist_hosts_state()
        hub.projection.set_hosts(hub._host_views())
        await hub._broadcast_snapshot()
        return {"ok": True, "host_id": host_id, "removed": removed}
    raise ValueError(f"unsupported host command: {kind}")
