"""Tests for AntigravityAcpDialect normalization, context window budget, error mapping, and quota parsing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanotask.acp import (
    AcpCapabilities,
    AcpConfigOption,
    AcpConfigOptionValue,
    AcpError,
    AcpModelChoice,
    AcpModelsState,
    InitializeResult,
    PermissionOption,
    get_acp_dialect,
    get_acp_profile,
)
from nanotask.acp.protocol import AcpAgentInfo, AcpSessionCapabilities
from nanotask.core.protocols import CommandResult


def test_antigravity_launch_env_and_init_validation() -> None:
    profile = get_acp_profile("antigravity")
    dialect = get_acp_dialect(profile.dialect_id)

    args = dialect.build_launch_args(profile, command="agy", extra_args=("--sandbox",), workspace="/repo")
    assert args == ["agy", "acp", "--stdio", "--sandbox", "--add-dir", "/repo"]

    env = dialect.build_env({"FOO": "bar"}, auto_compact_override="800K")
    assert env["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
    assert env["AGY_CLI_AUTO_COMPACT_OVERRIDE"] == "800K"

    valid = InitializeResult(
        protocolVersion=1,
        agentInfo=AcpAgentInfo(name="Antigravity ACP Server", version="1.6.5"),
        agentCapabilities=AcpCapabilities(
            loadSession=True,
            sessionCapabilities=AcpSessionCapabilities(list={}, resume={}),
        ),
    )
    dialect.validate_initialize(profile, valid)

    old = InitializeResult(
        protocolVersion=1,
        agentInfo=AcpAgentInfo(name="Antigravity ACP Server", version="1.5.10"),
        agentCapabilities=valid.agent_capabilities,
    )
    with pytest.raises(AcpError, match="below required 1.5.16"):
        dialect.validate_initialize(profile, old)


def test_antigravity_tool_normalization_and_warnings(tmp_path: Path) -> None:
    dialect = get_acp_dialect("antigravity")
    norm = dialect.normalize_tool_update({
        "toolCallId": "c1",
        "kind": "execute",
        "status": "completed",
        "rawInput": {"CommandLine": "git status", "WorkingDirectory": "/ws"},
        "rawOutput": {"combinedOutput": "clean", "exitCode": 1},
    })
    assert norm.call_id == "c1"
    assert norm.name == "exec"
    assert norm.arguments == {"command": "git status", "cwd": "/ws"}
    assert norm.output.startswith("exit_code=1 timed_out=False duration=0.00s\n[stdout]\nclean")
    assert norm.is_error is True

    # NanoTask MCP tools unwrap Arguments envelope and map to canonical UI tool names
    nt_read = dialect.normalize_tool_update({
        "toolCallId": "c2",
        "kind": "other",
        "status": "completed",
        "rawInput": {
            "ServerName": "nanotask",
            "ToolName": "nt_read",
            "Arguments": {"host": "mac", "path": "/repo/app.py", "offset": 10, "limit": 50},
        },
        "rawOutput": "    10|print('hi')",
    })
    assert nt_read.name == "read"
    assert nt_read.arguments == {"host": "mac", "path": "/repo/app.py", "offset": 10, "limit": 50}

    nt_edit = dialect.normalize_tool_update({
        "toolCallId": "c3",
        "kind": "other",
        "status": "completed",
        "rawInput": {
            "ServerName": "nanotask",
            "ToolName": "nt_edit",
            "Arguments": {"host": "mac", "path": "/repo/app.py", "old_string": "a", "new_string": "b"},
        },
    })
    assert nt_edit.name == "edit"
    assert nt_edit.arguments == {"host": "mac", "path": "/repo/app.py", "old_string": "a", "new_string": "b"}

    # Native local read & edit (via ACP diff block)
    local_read = dialect.normalize_tool_update({
        "toolCallId": "c4",
        "kind": "read",
        "title": "File src/main.py",
        "status": "completed",
        "rawInput": {"Path": "C:\\repo\\src\\main.py", "StartLine": 5, "EndLine": 24},
    })
    assert local_read.name == "read"
    assert local_read.arguments == {"path": "C:\\repo\\src\\main.py", "offset": 5, "limit": 20}

    local_diff = dialect.normalize_tool_update({
        "toolCallId": "c5",
        "kind": "edit",
        "status": "completed",
        "content": [{"type": "diff", "path": "src/main.py", "oldText": "old\n", "newText": "new\n"}],
    })
    assert local_diff.name == "edit"
    assert local_diff.arguments == {"path": "src/main.py", "old_string": "old\n", "new_string": "new\n"}

    # Internal Antigravity schema & step-output reads collapse to clean labels
    schema_read = dialect.normalize_tool_update({
        "toolCallId": "c6",
        "kind": "read",
        "title": "File ../../../../.gemini/antigravity-cli/mcp/nanotask/nt_read.json",
        "rawInput": {"Path": "C:\\Users\\u\\.gemini\\antigravity-cli\\mcp\\nanotask\\nt_read.json"},
    })
    assert schema_read.name == "MCP schema: nanotask/nt_read"
    assert schema_read.arguments == {}

    # Spilled output URI is hydrated inline
    spill = tmp_path / ".gemini" / "antigravity-cli" / "brain" / "sid1" / ".system_generated" / "steps" / "42" / "output.txt"
    spill.parent.mkdir(parents=True)
    spill.write_text("host=ssh://mac exit_code=0 timed_out=False duration=0.12s\n[stdout]\nhello", encoding="utf-8")
    spilled_exec = dialect.normalize_tool_update({
        "toolCallId": "c7",
        "kind": "other",
        "status": "completed",
        "rawInput": {"ServerName": "nanotask", "ToolName": "nt_exec", "Arguments": {"host": "mac", "command": "echo hello"}},
        "rawOutput": spill.as_uri(),
    })
    assert spilled_exec.name == "exec"
    assert spilled_exec.arguments == {"host": "mac", "command": "echo hello"}
    assert "hello" in spilled_exec.output

    opts = (
        PermissionOption(
            optionId="allow",
            name="Allow",
            kind="allow_always",
            _meta={"agy.security.warning": {"message": "Runs arbitrary shell command"}},
        ),
    )
    assert dialect.extract_permission_warning(opts) == "Runs arbitrary shell command"


def test_antigravity_context_window_and_error_classification() -> None:
    dialect = get_acp_dialect("antigravity")
    assert dialect.resolve_context_window(1_048_576, model_id="gemini-4-neon-high", env={}) == 512_000
    assert (
        dialect.resolve_context_window(
            1_048_576,
            model_id="gemini-4-neon-high",
            env={"AGY_CLI_AUTO_COMPACT_OVERRIDE": "900K"},
        )
        == 1_048_576
    )

    auth_cls = dialect.classify_error(AcpError("Authentication required", code=-32000))
    assert auth_cls.category == "auth"

    lost_cls = dialect.classify_error(AcpError("Session not found: abc"))
    assert lost_cls.category == "session_lost" and lost_cls.replaces_session

    cc_cls = dialect.classify_error(
        AcpError('Cloud Code Assist API error (400): {"error":{"message":"Invalid model"}}')
    )
    assert cc_cls.category == "provider" and cc_cls.message == "Invalid model"


@pytest.mark.asyncio
async def test_antigravity_probe_quota_parses_real_schema(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sample = {
        "status": "SUCCESS",
        "response": "Gemini Models\t94%\nClaude\t100%",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "name": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remaining_fraction": 0.94,
                                "reset_time": "2027-01-04T01:56:24Z",
                            }
                        ],
                    }
                ]
            },
        },
    }

    async def _fake_run_command(*args: object, **kwargs: object) -> CommandResult:
        return CommandResult(exit_code=0, stdout=json.dumps(sample) + "\n", stderr="")

    monkeypatch.setattr("nanotask.acp.dialects.antigravity.run_command", _fake_run_command)
    dialect = get_acp_dialect("antigravity")
    snap = await dialect.probe_quota(command="agy", env={}, cwd=str(tmp_path))
    assert snap.supported is True
    assert snap.error == ""
    assert len(snap.buckets) == 1
    assert snap.buckets[0].group == "Gemini Models"
    assert snap.buckets[0].remaining_fraction == pytest.approx(0.94)


def test_antigravity_build_model_catalog_folds_families_and_efforts() -> None:
    dialect = get_acp_dialect("antigravity")
    models = AcpModelsState(
        currentModelId="gemini-4-neon-high",
        availableModels=[
            AcpModelChoice(modelId="gemini-4-neon-high", name="Gemini Neon (High)"),
            AcpModelChoice(modelId="gemini-4-neon-xhigh", name="Gemini Neon (XHigh)"),
            AcpModelChoice(modelId="gemini-4-neon-low", name="Gemini Neon (Low)"),
            AcpModelChoice(modelId="gemini-4-carbon-medium", name="Gemini Carbon (Medium)"),
            AcpModelChoice(modelId="gemini-pro-orchestrator-neon", name="Orchestrator (Neon)"),
            AcpModelChoice(modelId="claude-opus-5-5-high", name="Claude Opus 5.5 (High)"),
            AcpModelChoice(modelId="claude-opus-5-5-low", name="Claude Opus 5.5 (Low)"),
        ],
    )
    opts = [
        AcpConfigOption(
            id="model",
            category="model",
            options=[
                AcpConfigOptionValue(value="gemini-4-neon", name="Gemini Neon"),
                AcpConfigOptionValue(value="gemini-4-carbon", name="Gemini Carbon"),
                AcpConfigOptionValue(value="gemini-pro-orchestrator-neon", name="Orchestrator (Neon)"),
                AcpConfigOptionValue(value="claude-opus-5-5", name="Claude Opus 5.5"),
            ],
        )
    ]
    catalog = dialect.build_model_catalog(models, opts)
    assert [f.family_id for f in catalog] == [
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-pro-orchestrator-neon",
        "claude-opus-5-5",
    ]
    neon = catalog[0]
    assert neon.display_name == "Gemini Neon"
    assert neon.group == "Gemini" and neon.quota_group == "Gemini Models"
    assert neon.default_model_id == "gemini-4-neon-high"
    assert [v.effort for v in neon.variants] == ["low", "high", "xhigh"]

    orch = catalog[2]
    assert orch.group == "Orchestrator" and orch.quota_group == "Gemini Models"
    assert [v.label for v in orch.variants] == ["Default"]

    claude = catalog[3]
    assert claude.group == "Claude" and claude.quota_group == "Claude and GPT models"
    assert [v.model_id for v in claude.variants] == ["claude-opus-5-5-low", "claude-opus-5-5-high"]
