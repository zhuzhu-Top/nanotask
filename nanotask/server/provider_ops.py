"""Provider and ACP configuration, instantiation, probing, and quota operations for ControlPlaneHub."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, cast

from nanotask.acp import AcpSessionPool, get_acp_dialect, get_acp_profile, list_acp_profiles
from nanotask.app import AcpRunDriver, Harness
from nanotask.core import Provider
from nanotask.providers import (
    AntigravityProvider,
    GatewayProvider,
    OpenAIProvider,
    ProviderKind,
    create_provider,
    detect_provider_kind,
    probe_provider,
)
from nanotask.server.protocol import (
    AcpModelFamilyView,
    AcpModelVariantView,
    AcpProfileView,
    AcpQuotaBucketView,
    AcpSettingsView,
    ProviderSettingsView,
    SettingsView,
)


def acp_profile_views() -> list[AcpProfileView]:
    return [
        AcpProfileView(
            id=p.id,
            display_name=p.display_name,
            default_command=p.default_command,
            supports_quota=p.supports_quota,
            supports_auto_compact_override=p.supports_auto_compact_override,
        )
        for p in list_acp_profiles()
    ]


def settings_from_harness(harness: Harness) -> SettingsView:
    profiles = acp_profile_views()
    if isinstance(harness.executor, AcpRunDriver):
        drv = harness.executor
        return SettingsView(
            execution_mode="acp",
            acp=AcpSettingsView(
                profile=drv.profile_id,
                command=drv.command,
                args=list(drv.extra_args),
                model=drv.model,
                effort=drv.effort,
                auto_compact_override=drv.auto_compact_override,
                permission_mode=drv.permission_mode,
                available_profiles=profiles,
            ),
            custom_system_prompt="",
        )

    prov = harness.engine.provider
    base_url = getattr(getattr(prov, "transport", None), "base_url", "http://127.0.0.1:8765/v1")
    api_surface = getattr(prov, "api_surface", "responses")
    effort = getattr(prov, "reasoning_effort", "off")
    kind = detect_provider_kind(prov)
    return SettingsView(
        execution_mode="provider",
        provider=ProviderSettingsView(
            kind=kind,
            base_url=str(base_url),
            model=str(getattr(prov, "model", "gpt-5.6-sol")),
            api_surface=cast(
                Literal["responses", "chat"],
                api_surface if api_surface in {"responses", "chat"} else "responses",
            ),
            reasoning_effort=cast(
                Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"],
                effort if effort in {"off", "minimal", "low", "medium", "high", "xhigh", "max"} else "off",
            ),
        ),
        acp=AcpSettingsView(available_profiles=profiles),
    )


def build_provider_from_view(prov: ProviderSettingsView, api_key: str | None) -> Provider:
    return create_provider(
        kind=prov.kind,
        model=prov.model,
        base_url=prov.base_url,
        api_key=api_key,
        api_surface=prov.api_surface,
        reasoning_effort=prov.reasoning_effort,
    )


def try_mutate_provider_in_place(
    current: Provider | None, prov: ProviderSettingsView, api_key: str | None
) -> bool:
    if (
        prov.kind == "openai"
        and isinstance(current, OpenAIProvider)
        and current.transport.base_url == prov.base_url.rstrip("/")
        and current.configured_key == api_key
    ):
        current.model = prov.model
        current.reasoning_effort = prov.reasoning_effort
        current.api_surface = prov.api_surface
        return True
    if (
        prov.kind == "antigravity"
        and isinstance(current, AntigravityProvider)
        and current.transport.base_url == prov.base_url.rstrip("/")
    ):
        current.model = prov.model
        current.reasoning_effort = prov.reasoning_effort
        return True
    if (
        prov.kind == "gateway"
        and isinstance(current, GatewayProvider)
        and current.transport.base_url == prov.base_url.rstrip("/").removesuffix("/v1")
        and current.configured_key == api_key
    ):
        current.model = prov.model
        current.reasoning_effort = prov.reasoning_effort
        return True
    return False


async def test_provider_into(
    settings: SettingsView,
    *,
    configured_key: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    prov = settings.provider
    base_url = str(payload.get("base_url") or prov.base_url)
    raw_surface = str(payload.get("api_surface") or prov.api_surface)
    api_surface = cast(
        Literal["responses", "chat"],
        raw_surface if raw_surface in {"responses", "chat"} else "responses",
    )
    raw_kind = str(payload.get("kind") or prov.kind)
    kind: ProviderKind = (
        cast(ProviderKind, raw_kind)
        if raw_kind in {"openai", "anthropic", "antigravity", "gateway"}
        else prov.kind
    )
    if kind == "antigravity" and not any(h in base_url for h in ("googleapis.com", "127.0.0.1", "localhost")):
        base_url = "https://daily-cloudcode-pa.googleapis.com"
    api_key = (
        str(payload.get("api_key", "")).strip() or None
        if kind == "antigravity" and kind != prov.kind
        else (str(payload.get("api_key", "")).strip() or configured_key)
    )

    cap, err = await probe_provider(
        kind=kind,
        model=prov.model,
        base_url=base_url,
        api_key=api_key,
        api_surface=api_surface,
        reasoning_effort=prov.reasoning_effort,
    )
    prov.healthy = cap.healthy
    if cap.healthy or kind == prov.kind:
        prov.kind = kind
        prov.base_url = base_url
        prov.api_surface = api_surface
        if cap.models or kind != "anthropic":
            prov.available_models = list(cap.models)
    prov.last_error = err
    return {"ok": prov.healthy, "models": prov.available_models}


def sync_acp_model_and_effort(acp: AcpSettingsView, raw: dict[str, Any]) -> None:
    if "model" in raw:
        acp.model = str(raw["model"]).strip()
        if "effort" not in raw:
            for fam in acp.model_catalog:
                matched = next((v for v in fam.variants if v.model_id == acp.model), None)
                if matched is not None:
                    acp.effort = matched.effort
                    break
    if "effort" in raw:
        acp.effort = str(raw["effort"]).strip()
        if "model" not in raw:
            for fam in acp.model_catalog:
                if any(v.model_id == acp.model for v in fam.variants) or fam.family_id == acp.model:
                    matched = next((v for v in fam.variants if v.effort == acp.effort), None)
                    if matched is not None:
                        acp.model = matched.model_id
                    break


def apply_acp_payload(acp: AcpSettingsView, raw: dict[str, Any]) -> None:
    if "profile" in raw:
        pid = str(raw["profile"]).strip()
        get_acp_profile(pid)
        if pid != acp.profile:
            acp.available_models = []
            acp.available_efforts = []
            acp.model_catalog = []
            acp.quota_buckets = []
            acp.quota_summary = ""
            acp.healthy = False
            acp.agent_version = ""
            acp.last_error = ""
        acp.profile = pid
    if "command" in raw:
        acp.command = str(raw["command"]).strip()
    if isinstance(raw.get("args"), list):
        acp.args = [str(a) for a in raw["args"]]
    sync_acp_model_and_effort(acp, raw)
    if "auto_compact_override" in raw:
        acp.auto_compact_override = str(raw["auto_compact_override"]).strip()
    if "expose_nanotask_mcp" in raw:
        acp.expose_nanotask_mcp = bool(raw["expose_nanotask_mcp"])
    if raw.get("mcp_tool_scope") in {"remote_and_selfdev", "all", "none"}:
        acp.mcp_tool_scope = raw["mcp_tool_scope"]
    if raw.get("permission_mode") in {"ask", "auto_read", "skip_all"}:
        acp.permission_mode = raw["permission_mode"]


async def refresh_acp_quota_into(
    acp: AcpSettingsView,
    *,
    command: str,
    env: dict[str, str],
    cwd: str,
) -> None:
    profile = get_acp_profile(acp.profile)
    dialect = get_acp_dialect(profile.dialect_id)
    snap = await dialect.probe_quota(command=command, env=env, cwd=cwd)
    acp.quota_buckets = [
        AcpQuotaBucketView(
            group=b.group,
            id=b.id,
            name=b.name,
            window=b.window,
            remaining_fraction=b.remaining_fraction,
            reset_time=b.reset_time,
        )
        for b in snap.buckets
    ]
    acp.quota_summary = snap.summary_text
    if snap.error:
        acp.last_error = snap.error


async def probe_acp_into(
    acp_pool: AcpSessionPool,
    acp: AcpSettingsView,
    *,
    workspace: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    profile_id = str(payload.get("profile") or acp.profile)
    command = str(payload.get("command") if "command" in payload else acp.command).strip()
    raw_args = payload.get("args")
    extra_args = tuple(str(a) for a in raw_args) if isinstance(raw_args, list) else tuple(acp.args)
    auto_compact = str(
        payload.get("auto_compact_override")
        if "auto_compact_override" in payload
        else acp.auto_compact_override
    )
    try:
        client = await acp_pool.acquire(
            profile_id=profile_id,
            command=command,
            extra_args=extra_args,
            cwd=Path(workspace),
            auto_compact_override=auto_compact,
        )
        sess = await client.new_session(str(Path(workspace).resolve()))
        acp.healthy = True
        acp.last_error = ""
        acp.agent_version = client.initialized.agent_info.version if client.initialized else ""
        if sess.models is not None:
            acp.available_models = [m.model_id for m in sess.models.available_models]
            if not acp.model and sess.models.current_model_id:
                acp.model = sess.models.current_model_id
        catalog = client.dialect.build_model_catalog(sess.models, sess.config_options)
        acp.model_catalog = [
            AcpModelFamilyView(
                family_id=fam.family_id,
                display_name=fam.display_name,
                group=fam.group,
                quota_group=fam.quota_group,
                default_model_id=fam.default_model_id,
                description=fam.description,
                variants=[
                    AcpModelVariantView(effort=v.effort, label=v.label, model_id=v.model_id)
                    for v in fam.variants
                ],
            )
            for fam in catalog
        ]
        if not acp.effort and acp.model:
            for fam_view in acp.model_catalog:
                matched = next((v for v in fam_view.variants if v.model_id == acp.model), None)
                if matched is not None and matched.effort:
                    acp.effort = matched.effort
                    break
        for opt in sess.config_options:
            if opt.category in {"thought_level", "reasoning_effort"} or opt.id in {
                "effort",
                "reasoning_effort",
                "thinking_level",
            }:
                acp.available_efforts = [v.value for v in opt.options]
                break
        if get_acp_profile(profile_id).supports_quota:
            await refresh_acp_quota_into(acp, command=client.command, env=client.effective_env, cwd=workspace)
    except Exception as exc:
        acp.healthy = False
        acp.last_error = str(exc)
    return {
        "ok": acp.healthy,
        "agent_version": acp.agent_version,
        "models": acp.available_models,
        "efforts": acp.available_efforts,
        "error": acp.last_error,
    }
