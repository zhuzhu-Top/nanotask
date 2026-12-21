"""Schedule heavy integration test modules first so xdist workers avoid long-tail stragglers."""

from __future__ import annotations

import pytest

_SLOW_MODULES: dict[str, int] = {
    "test_selfdev_and_fixes.py": 0,
    "test_snapshots.py": 1,
    "test_terminal_pty.py": 2,
    "test_capabilities_full.py": 3,
    "test_platform.py": 4,
    "test_workspace_api.py": 5,
    "test_hub_continuity.py": 6,
}

_INTEGRATION_TESTS: set[str] = {
    "test_git_snapshot_preview_gives_clear_error_when_workspace_is_not_git",
    "test_active_worktree_switches_tools_and_cleans_artifact_paths",
    "test_workspace_agents_md_rules_mission_update_and_read_lints",
    "test_selfdev_worktree_verify_apply_and_rollback_ref",
    "test_worktree_custom_verify_json_and_restart_recovery",
    "test_selfdev_reload_endpoint_requires_supervisor",
    "test_git_shadow_index_preserves_uncommitted_work_and_supports_undo",
    "test_non_git_cas_snapshot_full_preview_restore_and_undo",
    "test_http_control_plane_auto_snapshot_restore_and_undo",
    "test_interactive_pty_websocket_and_agent_bg_streaming",
    "test_skills_preload_mcp_import_policy_readonly_rename_and_terminal",
    "test_workspace_tree_file_edit_changes_and_revert",
    "test_process_tree_kill_leaves_no_grandchild_orphan",
    "test_run_command_timeout_and_cancel",
    "test_local_target_exec_command",
    "test_target_glob_pathnames_and_braces",
    "test_target_glob_skips_symlinks",
    "test_shell_pack_foreground_and_background",
    "test_git_iso_pack_reads_status_and_diff",
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    integration_mark = pytest.mark.integration
    for item in items:
        if item.name in _INTEGRATION_TESTS:
            item.add_marker(integration_mark)
    items.sort(key=lambda item: _SLOW_MODULES.get(item.path.name, 50))
