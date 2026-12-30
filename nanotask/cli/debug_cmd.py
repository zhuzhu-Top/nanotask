"""AI Debug Bridge subcommands (`nanotask debug ...`)."""

from __future__ import annotations

import json
from typing import Annotated

import httpx
import typer

debug_app = typer.Typer(help="AI Debug Bridge diagnostics against a live NanoTask server.")


@debug_app.command("ui-state")
def debug_ui_state(
    url: Annotated[str, typer.Option("--url")] = "http://127.0.0.1:8787",
    token: Annotated[str | None, typer.Option("--token", envvar="NANOTASK_TOKEN")] = None,
    diff: Annotated[bool, typer.Option("--diff")] = False,
) -> None:
    """Query the live AI Debug Bridge for authoritative projection, frontend telemetry, and state diff."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = httpx.get(
        f"{url.rstrip('/')}/api/debug/ui-state",
        params={"diff": "1" if diff else "0"},
        headers=headers,
        timeout=10.0,
    )
    resp.raise_for_status()
    typer.echo(json.dumps(resp.json(), ensure_ascii=False, indent=2))


@debug_app.command("ui-action")
def debug_ui_action(
    action_json: Annotated[str, typer.Argument(help="JSON object describing semantic UI store action.")],
    url: Annotated[str, typer.Option("--url")] = "http://127.0.0.1:8787",
    token: Annotated[str | None, typer.Option("--token", envvar="NANOTASK_TOKEN")] = None,
) -> None:
    """Dispatch a semantic action to the connected UI store via AI Debug Bridge."""
    payload = json.loads(action_json)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = httpx.post(
        f"{url.rstrip('/')}/api/debug/ui-action",
        json=payload,
        headers=headers,
        timeout=10.0,
    )
    resp.raise_for_status()
    typer.echo(json.dumps(resp.json(), ensure_ascii=False, indent=2))
