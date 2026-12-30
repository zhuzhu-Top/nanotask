"""End-to-end tests for decoupled LAN NanoTask Model Gateway + GatewayProvider + RunEngine."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from aiohttp import web

from nanotask.core import (
    CancellationToken,
    Message,
    ProviderError,
    ProviderResponse,
    RunEngine,
    RunState,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolSpec,
    tool,
)
from nanotask.gateway import (
    ClientTokenConfig,
    GatewayConfig,
    GatewayRouter,
    UpstreamConfig,
    create_gateway_app,
    load_gateway_config,
)
from nanotask.providers import GatewayProvider, ProviderAuthError, ProviderCapabilities
from nanotask.storage import InMemoryStore


class _FakeUpstreamProvider:
    def __init__(self, models: tuple[str, ...]) -> None:
        self.model = models[0]
        self._models = models
        self.seen_cache_keys: list[str | None] = []
        self.seen_messages: list[Sequence[Message]] = []
        self.calls = 0

    async def health(self) -> ProviderCapabilities:
        return ProviderCapabilities(healthy=True, models=self._models, api_surface="fake")

    async def close(self) -> None:
        return None

    async def complete(
        self,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        *,
        ephemeral_tail: Sequence[str] = (),
        cache_key: str | None = None,
        on_delta: Any = None,
        on_thought: Any = None,
        cancel: CancellationToken | None = None,
    ) -> ProviderResponse:
        self.calls += 1
        self.seen_cache_keys.append(cache_key)
        self.seen_messages.append(tuple(messages))
        if on_thought is not None:
            res = on_thought("Analyzing request...")
            if res is not None:
                await res
        if self.calls == 1:
            return ProviderResponse(
                text="",
                tool_calls=(ToolCall(id="call_gw_1", name="echo_tool", arguments={"msg": "hello"}),),
                usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=40, reasoning_tokens=10),
                finish_reason="stop",
                metadata={
                    "reasoning_summary": "Analyzing request...",
                    "antigravity_parts": [
                        {"thought": True, "text": "Analyzing request..."},
                        {
                            "functionCall": {"id": "call_gw_1", "name": "echo_tool", "args": {"msg": "hello"}},
                            "thoughtSignature": "GW_SIG_PRESERVED_123==",
                        },
                    ],
                },
            )
        if on_delta is not None:
            res = on_delta("Echoed: ")
            if res is not None:
                await res
            res2 = on_delta("hello!")
            if res2 is not None:
                await res2
        return ProviderResponse(
            text="Echoed: hello!",
            usage=TokenUsage(input_tokens=180, output_tokens=12, cached_tokens=120, reasoning_tokens=5),
            finish_reason="stop",
            metadata={"reasoning_summary": "Analyzing request..."},
        )


def test_gateway_config_fail_closed_and_toml_env_indirection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="non-loopback host"):
        GatewayConfig(
            host="0.0.0.0",
            upstreams=[UpstreamConfig(id="ag", kind="antigravity", models=["gemini-*"])],
            clients=[],
        )

    monkeypatch.setenv("TEST_ALICE_GW_TOK", "nt_sk_alice_secret")
    cfg_file = tmp_path / "gateway.toml"
    cfg_file.write_text(
        """
[server]
host = "0.0.0.0"
port = 8766

[[upstreams]]
id = "ag"
kind = "antigravity"
models = ["gemini-*", "claude-*"]

[[clients]]
user = "alice"
token = "env:TEST_ALICE_GW_TOK"
allowed_models = ["gemini-*"]
max_concurrent = 2
rpm = 20
""".strip(),
        encoding="utf-8",
    )
    loaded = load_gateway_config(cfg_file)
    assert loaded.host == "0.0.0.0" and loaded.port == 8766
    router = GatewayRouter(loaded, provider_overrides={"ag": _FakeUpstreamProvider(("gemini-4-neon-high",))})
    assert router.authenticate("nt_sk_alice_secret").user == "alice"


@pytest.mark.asyncio
async def test_gateway_e2e_auth_allowlist_ratelimit_usage_and_lossless_thought_signature(
    tmp_path: Path,
) -> None:
    fake_ag = _FakeUpstreamProvider(("gemini-4-neon-high", "claude-opus-5-5-high"))
    usage_log = tmp_path / "usage.jsonl"
    cfg = GatewayConfig(
        host="127.0.0.1",
        port=8766,
        admin_token="admin_secret_tok",
        usage_log_path=str(usage_log),
        upstreams=[UpstreamConfig(id="ag", kind="antigravity", models=["gemini-*", "claude-*"])],
        clients=[
            ClientTokenConfig(
                user="alice",
                token="tok_alice",
                allowed_models=["gemini-*"],
                max_concurrent=2,
                rpm=10,
            ),
            ClientTokenConfig(
                user="bob",
                token="tok_bob",
                allowed_models=["claude-*"],
                max_concurrent=1,
                rpm=1,
            ),
        ],
    )
    router = GatewayRouter(cfg, provider_overrides={"ag": fake_ag})
    app = create_gateway_app(router)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="127.0.0.1", port=0)
    await site.start()
    assert site._server is not None
    port = site._server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    try:
        # 1. Missing/invalid Bearer token rejected with 401
        bad_prov = GatewayProvider(base_url=base_url, model="gemini-4-neon-high", api_key="wrong_tok")
        try:
            assert (await bad_prov.health()).healthy is False
            with pytest.raises(ProviderAuthError, match="401"):
                await bad_prov.complete("sys", [Message.user("hi")], [])
        finally:
            await bad_prov.close()

        # 2. Per-user /v1/models allowlist filtering + 403 on disallowed model
        alice_prov = GatewayProvider(base_url=base_url, model="gemini-4-neon-high", api_key="tok_alice")
        bob_prov = GatewayProvider(base_url=base_url, model="gemini-4-neon-high", api_key="tok_bob")
        try:
            alice_cap = await alice_prov.health()
            assert alice_cap.healthy is True and alice_cap.models == ("gemini-4-neon-high",)
            bob_cap = await bob_prov.health()
            assert bob_cap.healthy is True and bob_cap.models == ("claude-opus-5-5-high",)

            with pytest.raises(ProviderAuthError, match="403"):
                await bob_prov.complete("sys", [Message.user("secret")], [])

            # 3. Full RunEngine multi-turn tool call + live thought streaming + thoughtSignature round-trip
            @tool(name="echo_tool", description="Echo input")
            async def echo_tool(msg: str) -> str:
                return f"ECHO:{msg}"

            store = InMemoryStore()
            from nanotask.core import ToolRegistry

            reg = ToolRegistry()
            reg.register(echo_tool)
            engine = RunEngine(provider=alice_prov, tools=reg, store=store)
            state = RunState(
                run_id="run_gw_1",
                thread_id="thread_alice_99",
                system_prompt="Be concise.",
                messages=[Message(role="user", parts=(TextPart("run echo"),), turn=0)],
            )
            res = await engine.run(state)
            assert res.status.value == "completed"
            assert res.final_text == "Echoed: hello!"
            assert res.turns == 2

            # Verify tenant-isolated cache key & lossless thoughtSignature replay on Turn 2
            assert fake_ag.seen_cache_keys == ["gw:alice:thread_alice_99", "gw:alice:thread_alice_99"]
            turn2_assistant = fake_ag.seen_messages[1][1]
            assert turn2_assistant.role == "assistant"
            assert any(
                p.get("thoughtSignature") == "GW_SIG_PRESERVED_123=="
                for p in turn2_assistant.metadata.get("antigravity_parts", [])
            )

            # Verify live thought deltas were emitted into RunEngine events
            events = await store.list_events("run_gw_1")
            thought_deltas = [
                ev.payload["thought"]
                for ev in events
                if ev.kind.value == "model.delta" and ev.payload.get("thought")
            ]
            assert thought_deltas == ["Analyzing request...", "Analyzing request..."]

            # 4. Per-user RPM enforcement (bob rpm=1)
            bob_claude = bob_prov.with_model("claude-opus-5-5-high")
            try:
                await bob_claude.complete("sys", [Message.user("one")], [])
                with pytest.raises(ProviderError, match="429"):
                    await bob_claude.complete("sys", [Message.user("two")], [])
            finally:
                await bob_claude.close()

            # 5. Admin usage summary & metadata-only JSONL log (no prompt plaintext)
            async with httpx.AsyncClient() as hc:
                r_unauth = await hc.get(f"{base_url}/admin/usage")
                assert r_unauth.status_code == 401
                r_admin = await hc.get(
                    f"{base_url}/admin/usage",
                    headers={"Authorization": "Bearer admin_secret_tok"},
                )
                assert r_admin.status_code == 200
                summary = r_admin.json()
                assert summary["users"]["alice"]["requests"] == 2
                assert summary["users"]["alice"]["input_tokens"] == 280
                assert summary["users"]["alice"]["cached_tokens"] == 160

            log_text = usage_log.read_text(encoding="utf-8")
            assert len(log_text.strip().splitlines()) == 3
            assert "run echo" not in log_text
            assert "tok_alice" not in log_text
        finally:
            await alice_prov.close()
            await bob_prov.close()
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_hub_webui_gateway_commands_lifecycle(tmp_path: Path) -> None:
    from nanotask.app import HarnessBuilder, HostRegistry
    from nanotask.core import ReplayProvider
    from nanotask.platform import pick_free_loopback_port
    from nanotask.server import ControlPlaneHub
    from nanotask.storage import SQLiteStore

    store = SQLiteStore(tmp_path / "gw_hub.sqlite3")
    hosts = HostRegistry(discover_ssh_config=False)
    hosts.register(hosts.get_config("local").model_copy(update={"workspace": str(tmp_path)}))
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([])).build()
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    free_port = pick_free_loopback_port()
    try:
        # 1. Fail-closed: enabling on 0.0.0.0 without any client token must refuse cleanly
        res_empty = await hub.handle_command({
            "type": "cmd.gateway.update",
            "payload": {"enabled": True, "bind_host": "0.0.0.0", "port": free_port},
        })
        assert res_empty["ok"] is False and res_empty["running"] is False

        # 2. Generate colleague token via WebUI command
        created = await hub.handle_command({
            "type": "cmd.gateway.client.create",
            "payload": {"user": "alice", "allowed_models": ["gemini-*"], "max_concurrent": 2, "rpm": 30},
        })
        assert created["ok"] is True
        assert created["token"].startswith("nt_sk_alice_")

        # 3. Enable gateway via WebUI toggle -> real listener starts on free_port
        started = await hub.handle_command({
            "type": "cmd.gateway.update",
            "payload": {"enabled": True, "bind_host": "127.0.0.1", "port": free_port},
        })
        assert started["ok"] is True and started["running"] is True
        async with httpx.AsyncClient() as hc:
            h = await hc.get(f"http://127.0.0.1:{free_port}/health")
            assert h.status_code == 200 and h.json()["service"] == "nanotask-gateway"

        # 4. Stop sharing via WebUI toggle -> listener stops cleanly
        stopped = await hub.handle_command({
            "type": "cmd.gateway.update",
            "payload": {"enabled": False},
        })
        assert stopped["ok"] is True and stopped["running"] is False
    finally:
        await hub.close()
        store.close()
