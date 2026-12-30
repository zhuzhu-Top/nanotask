"""Antigravity (`agy acp`) dialect implementation & quota probe."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from nanotask.acp.dialect import (
    AcpAgentProfile,
    AcpErrorClassification,
    AcpModelFamily,
    AcpModelVariant,
    AcpQuotaBucket,
    AcpQuotaSnapshot,
    GenericAcpDialect,
    NormalizedToolUpdate,
    register_acp_dialect,
)
from nanotask.acp.protocol import (
    AcpConfigOption,
    AcpError,
    AcpModelsState,
    InitializeResult,
    PermissionOption,
)
from nanotask.platform import run_command

_NEON_RAW_WINDOW = 1_048_576
_NEON_DEFAULT_BUDGET = 512_000
_EFFORT_ORDER = {"off": 0, "minimal": 1, "low": 2, "medium": 3, "high": 4, "xhigh": 5, "max": 6}
_EFFORT_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "XHigh", "max": "Max", "minimal": "Minimal", "off": "Off"}
_EFFORT_NAME_RE = re.compile(r"^(?P<base>.+?)\s+\((?P<effort>Low|Medium|High|XHigh|Extra|Max|Minimal|Off)\)$", re.IGNORECASE)
_CLOUD_CODE_ERR_RE = re.compile(r"^Cloud Code Assist API error \(\d{3}\):\s*(\{.*\})$", re.DOTALL)
_THOUGHT_SIG_RE = re.compile(r"Corrupted thought signature.*?\b(?:INVALID_ARGUMENT|code 400|Error 400)\b", re.DOTALL)
_QUOTA_RE = re.compile(r"(quota exhausted|rate limit|429|resource_exhausted|limit reached)", re.IGNORECASE)
_AGY_MCP_SCHEMA_RE = re.compile(r"(?:^|[\\/])\.gemini[\\/]antigravity-cli[\\/]mcp[\\/]([^\\/]+)[\\/]([^\\/]+)\.json$", re.IGNORECASE)
_AGY_STEP_OUT_RE = re.compile(r"(?:^|[\\/])\.system_generated[\\/]steps[\\/](\d+)[\\/]output\.txt$", re.IGNORECASE)
_SPILLED_URI_RE = re.compile(r"^file:///(.+\.gemini/antigravity-cli/brain/.+/\.system_generated/steps/\d+/output\.txt)$", re.IGNORECASE)
_MAX_INLINE_SPILL_BYTES = 32_768
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"})

_NANOTASK_MCP_CANONICAL: dict[str, str] = {
    "nt_read": "read",
    "nt_edit": "edit",
    "nt_write": "write",
    "nt_apply_patch": "apply_patch",
    "nt_exec": "exec",
    "nt_grep": "grep",
    "nt_glob": "glob",
    "nt_list_dir": "list_dir",
    "nt_move": "move",
    "nt_delete": "delete",
    "nt_process": "process",
    "host_transfer": "host_transfer",
    "read_lints": "read_lints",
}


def _parse_version_tuple(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for seg in version.strip().lstrip("v").split("."):
        digits = "".join(ch for ch in seg if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _pick_first_str(mapping: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str):
            return val
    return None


def _pick_first_int(mapping: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    return None


def _first_location_path(raw: Mapping[str, Any]) -> str:
    locs = raw.get("locations")
    if isinstance(locs, list):
        for loc in locs:
            if isinstance(loc, Mapping):
                p = loc.get("path")
                if isinstance(p, str) and p.strip():
                    return p.strip()
    return ""


def _extract_acp_diff_block(raw: Mapping[str, Any]) -> tuple[str, str, str] | None:
    content = raw.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, Mapping) and item.get("type") == "diff":
            path = str(item.get("path") or "").strip()
            old_text = str(item.get("oldText") or "")
            new_text = str(item.get("newText") or "")
            return path, old_text, new_text
    return None


def _hydrate_spilled_output(output: str) -> str:
    stripped = output.strip()
    if not _SPILLED_URI_RE.match(stripped):
        return output
    parsed = urlparse(stripped)
    raw_path = unquote(parsed.path)
    if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
        raw_path = raw_path[1:]
    target = Path(raw_path)
    if not target.is_file():
        return output
    try:
        data = target.read_bytes()[: _MAX_INLINE_SPILL_BYTES + 1]
    except OSError:
        return output
    text = data[:_MAX_INLINE_SPILL_BYTES].decode("utf-8", errors="replace")
    if len(data) > _MAX_INLINE_SPILL_BYTES:
        text += "\n... [truncated spilled output]"
    return text


def _normalize_native_tool(
    raw: Mapping[str, Any],
    base: NormalizedToolUpdate,
    raw_input: Mapping[str, Any],
    output: str,
) -> tuple[str, dict[str, Any]]:
    kind = base.kind
    loc_path = _first_location_path(raw)
    if kind == "execute":
        cmd = _pick_first_str(raw_input, "CommandLine", "command_line", "commandLine", "command")
        cwd = _pick_first_str(raw_input, "Cwd", "WorkingDirectory", "working_dir", "workingDir", "cwd")
        args = {"command": cmd, **({"cwd": cwd} if cwd else {})} if cmd is not None else dict(base.arguments)
        return "exec", args

    diff_block = _extract_acp_diff_block(raw)
    if diff_block is not None or kind == "edit":
        path = (diff_block[0] if diff_block and diff_block[0] else "") or (
            _pick_first_str(raw_input, "TargetFile", "Path", "FilePath", "file_path", "path") or loc_path
        )
        old_s = diff_block[1] if diff_block is not None else (
            _pick_first_str(raw_input, "TargetContent", "OldString", "old_string", "old_text") or ""
        )
        new_s = diff_block[2] if diff_block is not None else (
            _pick_first_str(raw_input, "ReplacementContent", "NewString", "new_string", "new_text") or ""
        )
        write_s = _pick_first_str(raw_input, "CodeContent", "Content", "content")
        if old_s or (diff_block is not None and old_s != "" and new_s != ""):
            return "edit", {"path": path, "old_string": old_s, "new_string": new_s}
        if write_s is not None:
            return "write", {"path": path, "content": write_s}
        if new_s:
            return "write", {"path": path, "content": new_s}
        return "edit", {"path": path, **dict(base.arguments)}

    read_path = _pick_first_str(raw_input, "Path", "AbsolutePath", "FilePath", "file_path", "path") or loc_path
    if kind == "read" or (read_path and base.name.startswith("File ")):
        if m := _AGY_MCP_SCHEMA_RE.search(read_path):
            return f"MCP schema: {m.group(1)}/{m.group(2)}", {}
        if m := _AGY_STEP_OUT_RE.search(read_path):
            return f"Step #{m.group(1)} output", {}
        if Path(read_path).suffix.casefold() in _IMAGE_EXTS or "binary file of type image/" in output:
            return "view_image", {"path": read_path}
        read_args: dict[str, Any] = {"path": read_path}
        start_line = _pick_first_int(raw_input, "StartLine", "start_line", "offset")
        end_line = _pick_first_int(raw_input, "EndLine", "end_line")
        limit = _pick_first_int(raw_input, "limit")
        if start_line is not None:
            read_args["offset"] = start_line
        if limit is not None:
            read_args["limit"] = limit
        elif start_line is not None and end_line is not None and end_line >= start_line:
            read_args["limit"] = end_line - start_line + 1
        return "read", read_args

    if kind == "search":
        pattern = _pick_first_str(raw_input, "Query", "Pattern", "pattern", "query")
        root = _pick_first_str(raw_input, "SearchPath", "Directory", "Path", "path", "root") or loc_path
        if pattern is not None:
            return "grep", {"pattern": pattern, **({"root": root} if root else {})}

    return base.name, dict(base.arguments)


class AntigravityAcpDialect(GenericAcpDialect):
    """Dialect handling Antigravity (`agy acp`) specifics without leaking into generic code."""

    dialect_id = "antigravity"

    def build_launch_args(
        self,
        profile: AcpAgentProfile,
        *,
        command: str,
        extra_args: tuple[str, ...],
        workspace: str,
    ) -> list[str]:
        args = [command, *profile.default_args, *extra_args]
        if workspace.strip() and "--add-dir" not in extra_args:
            args.extend(["--add-dir", workspace])
        return args

    def build_env(
        self,
        base_env: Mapping[str, str],
        *,
        auto_compact_override: str = "",
    ) -> dict[str, str]:
        merged = dict(base_env)
        merged["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        override = auto_compact_override.strip()
        if override:
            merged["AGY_CLI_AUTO_COMPACT_OVERRIDE"] = override
        return merged

    def validate_initialize(self, profile: AcpAgentProfile, init: InitializeResult) -> None:
        super().validate_initialize(profile, init)
        version = init.agent_info.version.strip()
        if profile.min_version and _parse_version_tuple(version) < _parse_version_tuple(profile.min_version):
            raise AcpError(
                f"Antigravity CLI version {version or 'unknown'} is below required {profile.min_version}"
            )
        resume_cap = init.agent_capabilities.session_capabilities.resume
        if not init.agent_capabilities.load_session or resume_cap is None or resume_cap is False:
            raise AcpError("Antigravity ACP Server does not advertise required loadSession/resume capabilities")

    def normalize_tool_update(self, raw: Mapping[str, Any]) -> NormalizedToolUpdate:
        base = super().normalize_tool_update(raw)
        raw_input_obj = raw.get("rawInput")
        raw_input: Mapping[str, Any] = raw_input_obj if isinstance(raw_input_obj, Mapping) else {}
        raw_output_obj = raw.get("rawOutput")
        raw_output: Mapping[str, Any] = raw_output_obj if isinstance(raw_output_obj, Mapping) else {}

        stdout = _pick_first_str(raw_output, "combinedOutput", "combined_output", "stdout")
        exit_code = raw_output.get("exitCode", raw_output.get("exit_code"))
        output = base.output
        if stdout is not None:
            if isinstance(exit_code, int) and base.kind == "execute":
                output = f"exit_code={exit_code} timed_out=False duration=0.00s\n[stdout]\n{stdout}"
            else:
                output = stdout
                if isinstance(exit_code, int) and exit_code != 0:
                    output = f"{stdout}\n[exit_code={exit_code}]".strip()
        output = _hydrate_spilled_output(output)
        is_error = base.is_error or (isinstance(exit_code, int) and exit_code != 0)

        mcp_server = _pick_first_str(raw_input, "ServerName", "serverName", "server_name")
        mcp_tool = _pick_first_str(raw_input, "ToolName", "toolName", "tool_name")
        if mcp_tool:
            inner_obj = raw_input.get("Arguments")
            if not isinstance(inner_obj, Mapping):
                inner_obj = raw_input.get("arguments")
            args = dict(inner_obj) if isinstance(inner_obj, Mapping) else {}
            if mcp_server == "nanotask" and mcp_tool in _NANOTASK_MCP_CANONICAL:
                name = _NANOTASK_MCP_CANONICAL[mcp_tool]
            else:
                name = f"{mcp_server}:{mcp_tool}" if mcp_server else mcp_tool
        else:
            name, args = _normalize_native_tool(raw, base, raw_input, output)
        return NormalizedToolUpdate(
            call_id=base.call_id,
            name=name,
            status=base.status,
            arguments=args,
            output=output,
            is_error=is_error,
            kind=base.kind,
        )

    def extract_permission_warning(self, options: tuple[PermissionOption, ...]) -> str:
        for opt in options:
            warn = opt.meta.get("agy.security.warning")
            if isinstance(warn, Mapping):
                msg = str(warn.get("message") or warn.get("title") or "").strip()
                if msg:
                    return msg
        return ""

    def classify_error(self, error: AcpError) -> AcpErrorClassification:
        text = f"{error}\n{error.data or ''}".strip()
        if error.code == -32000 or "authentication required" in text.casefold():
            return AcpErrorClassification(
                category="auth",
                message="Antigravity authentication required; sign in with `agy login` or configure GEMINI_API_KEY.",
            )
        if "session not found" in text.casefold() or "failed to rebuild agent" in text.casefold():
            return AcpErrorClassification(category="session_lost", message=text, replaces_session=True)
        if _THOUGHT_SIG_RE.search(text):
            return AcpErrorClassification(category="session_lost", message=text, replaces_session=True)
        if _QUOTA_RE.search(text):
            return AcpErrorClassification(category="quota", message=text, retryable=True)
        m = _CLOUD_CODE_ERR_RE.match(str(error).strip())
        if m:
            try:
                parsed = json.loads(m.group(1))
                detail = parsed["error"]["message"]
                return AcpErrorClassification(category="provider", message=str(detail))
            except Exception:
                pass
        return AcpErrorClassification(category="unknown", message=str(error), retryable=error.retryable)

    def classify_notice(self, text: str) -> AcpErrorClassification | None:
        stripped = text.strip()
        if "Session not found" in stripped or "Failed to rebuild agent:" in stripped:
            return AcpErrorClassification(category="session_lost", message=stripped, replaces_session=True)
        if _THOUGHT_SIG_RE.search(stripped):
            return AcpErrorClassification(category="session_lost", message=stripped, replaces_session=True)
        if _QUOTA_RE.search(stripped) and stripped.startswith("\u26a0"):
            return AcpErrorClassification(category="quota", message=stripped.lstrip("\u26a0 "), retryable=True)
        return None

    def resolve_context_window(
        self,
        reported_tokens: int,
        *,
        model_id: str,
        env: Mapping[str, str],
    ) -> int:
        if reported_tokens != _NEON_RAW_WINDOW or env.get("AGY_CLI_AUTO_COMPACT_OVERRIDE", "").strip():
            return reported_tokens
        if "neon" in model_id.casefold():
            return _NEON_DEFAULT_BUDGET
        return reported_tokens

    async def probe_quota(
        self,
        *,
        command: str,
        env: Mapping[str, str],
        cwd: str,
    ) -> AcpQuotaSnapshot:
        probe_env = self.build_env(env)
        res = await run_command(
            [command, "usage", "--output-format", "json"],
            cwd=Path(cwd),
            timeout=30.0,
            env=probe_env,
        )
        if res.timed_out:
            return AcpQuotaSnapshot(supported=True, error="Antigravity usage probe timed out")
        if res.exit_code != 0:
            err = (res.stderr or res.stdout).strip() or f"exit code {res.exit_code}"
            return AcpQuotaSnapshot(supported=True, error=err)
        try:
            payload = json.loads(res.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            return AcpQuotaSnapshot(supported=True, error=f"Invalid usage JSON: {exc}")
        if payload.get("status") != "SUCCESS":
            return AcpQuotaSnapshot(supported=True, error=str(payload.get("response") or payload.get("status")))
        groups = payload.get("command", {}).get("data", {}).get("groups", [])
        buckets: list[AcpQuotaBucket] = []
        for group in groups:
            if not isinstance(group, Mapping):
                continue
            gname = str(group.get("name") or "")
            for item in group.get("buckets") or ():
                if not isinstance(item, Mapping):
                    continue
                buckets.append(
                    AcpQuotaBucket(
                        group=gname,
                        id=str(item.get("id") or ""),
                        name=str(item.get("name") or ""),
                        window=str(item.get("window") or ""),
                        remaining_fraction=float(item["remaining_fraction"]),
                        reset_time=str(item.get("reset_time") or ""),
                    )
                )
        return AcpQuotaSnapshot(
            supported=True,
            buckets=tuple(buckets),
            summary_text=str(payload.get("response") or "").strip(),
        )

    def build_model_catalog(
        self,
        models: AcpModelsState | None,
        config_options: Sequence[AcpConfigOption] = (),
    ) -> tuple[AcpModelFamily, ...]:
        if models is None or not models.available_models:
            return ()
        base_names: dict[str, str] = {}
        base_order: list[str] = []
        for opt in config_options:
            if opt.category == "model" or opt.id == "model":
                for val in opt.options:
                    base_names[val.value] = val.name or val.value
                    base_order.append(val.value)
                break

        grouped: dict[str, list[AcpModelVariant]] = {}
        display_by_fid: dict[str, str] = {}
        desc_by_fid: dict[str, str] = {}
        for choice in models.available_models:
            fid, display, effort_key, effort_label = _split_antigravity_variant(
                choice.model_id, choice.name, base_names
            )
            grouped.setdefault(fid, []).append(
                AcpModelVariant(effort=effort_key, label=effort_label, model_id=choice.model_id)
            )
            display_by_fid.setdefault(fid, display)
            if choice.description and fid not in desc_by_fid:
                desc_by_fid[fid] = choice.description

        ordered_ids = [fid for fid in base_order if fid in grouped]
        for fid in grouped:
            if fid not in ordered_ids:
                ordered_ids.append(fid)

        families: list[AcpModelFamily] = []
        for fid in ordered_ids:
            variants = sorted(
                grouped[fid],
                key=lambda v: _EFFORT_ORDER.get(v.effort, 99),
            )
            display = display_by_fid[fid]
            group_name, quota_group = _classify_antigravity_group(fid, display)
            default_id = _pick_default_variant_id(variants, models.current_model_id)
            families.append(
                AcpModelFamily(
                    family_id=fid,
                    display_name=display,
                    group=group_name,
                    quota_group=quota_group,
                    default_model_id=default_id,
                    description=desc_by_fid.get(fid, ""),
                    variants=tuple(variants),
                )
            )
        return tuple(families)


def _split_antigravity_variant(
    model_id: str,
    name: str,
    base_names: Mapping[str, str],
) -> tuple[str, str, str, str]:
    match = _EFFORT_NAME_RE.match(name.strip())
    if match:
        raw_effort = match.group("effort").casefold()
        effort_key = "xhigh" if raw_effort == "extra" else raw_effort
        effort_label = _EFFORT_LABELS.get(effort_key, match.group("effort"))
        suffix = f"-{effort_key}"
        fid = model_id[: -len(suffix)] if model_id.endswith(suffix) else model_id
        display = base_names.get(fid, match.group("base").strip())
        return fid, display, effort_key, effort_label
    return model_id, base_names.get(model_id, name or model_id), "", "Default"


def _classify_antigravity_group(family_id: str, display_name: str) -> tuple[str, str]:
    low_id = family_id.casefold()
    low_disp = display_name.casefold()
    if "orchestrator" in low_id or "orchestrator" in low_disp:
        return "Orchestrator", "Gemini Models"
    if low_id.startswith("claude") or "claude" in low_disp:
        return "Claude", "Claude and GPT models"
    if "gpt" in low_id or "gpt" in low_disp:
        return "GPT", "Claude and GPT models"
    if low_id.startswith("gemini") or "gemini" in low_disp:
        return "Gemini", "Gemini Models"
    return "Other", ""


def _pick_default_variant_id(variants: Sequence[AcpModelVariant], current_model_id: str) -> str:
    for v in variants:
        if v.model_id == current_model_id:
            return v.model_id
    for pref in ("medium", "high", "low"):
        for v in variants:
            if v.effort == pref:
                return v.model_id
    return variants[0].model_id if variants else ""


register_acp_dialect(AntigravityAcpDialect())
