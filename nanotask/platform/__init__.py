"""Layer 1: Cross-platform OS & SSH boundary."""

from nanotask.platform.encoding import console_encoding, decode_output, decode_stream_chunk
from nanotask.platform.grep import grep_target_matches
from nanotask.platform.lock import DirectoryLock, DirectoryLockedError
from nanotask.platform.paths import (
    AppPaths,
    list_filesystem_roots,
    list_quick_dirs,
    resolve_app_paths,
)
from nanotask.platform.process import (
    ManagedProcess,
    format_command,
    local_shell_info,
    run_command,
    spawn_managed_process,
)
from nanotask.platform.pty import (
    PTYSession,
    SSHPTYSession,
    TerminalSession,
    build_remote_shell_command,
    default_local_shell,
    spawn_pty,
    spawn_ssh_pty,
)
from nanotask.platform.sandbox import PathSandbox, SandboxViolationError
from nanotask.platform.secrets import (
    EncryptedFileSecretStore,
    EnvSecretStore,
    KeyringSecretStore,
    SecretBackendKind,
    SecretRedactor,
    SecretStore,
    SecretStoreError,
    create_secret_store,
    read_os_generic_credential,
)
from nanotask.platform.snapshots import (
    RestoreFileImpact,
    RestoreOutcome,
    RestorePreview,
    SnapshotBackend,
    SnapshotRecord,
    WorkspaceSnapshotManager,
)
from nanotask.platform.ssh import (
    RemoteDaemonTunnel,
    SSHConnectionPool,
    SSHEndpoint,
    SSHHostConfig,
    build_asyncssh_connect_kwargs,
    close_ssh_pool,
    get_ssh_pool,
    is_ssh_endpoint_connected,
    parse_ssh_config,
    pick_free_loopback_port,
)
from nanotask.platform.target import LocalTarget, SSHTarget

__all__ = [
    "AppPaths",
    "DirectoryLock",
    "DirectoryLockedError",
    "EncryptedFileSecretStore",
    "EnvSecretStore",
    "KeyringSecretStore",
    "LocalTarget",
    "ManagedProcess",
    "PTYSession",
    "PathSandbox",
    "RemoteDaemonTunnel",
    "RestoreFileImpact",
    "RestoreOutcome",
    "RestorePreview",
    "SSHConnectionPool",
    "SSHEndpoint",
    "SSHHostConfig",
    "SSHPTYSession",
    "SSHTarget",
    "SandboxViolationError",
    "SecretBackendKind",
    "SecretRedactor",
    "SecretStore",
    "SecretStoreError",
    "SnapshotBackend",
    "SnapshotRecord",
    "TerminalSession",
    "WorkspaceSnapshotManager",
    "build_asyncssh_connect_kwargs",
    "build_remote_shell_command",
    "close_ssh_pool",
    "console_encoding",
    "create_secret_store",
    "decode_output",
    "decode_stream_chunk",
    "default_local_shell",
    "format_command",
    "get_ssh_pool",
    "grep_target_matches",
    "is_ssh_endpoint_connected",
    "list_filesystem_roots",
    "list_quick_dirs",
    "local_shell_info",
    "parse_ssh_config",
    "pick_free_loopback_port",
    "read_os_generic_credential",
    "resolve_app_paths",
    "run_command",
    "spawn_managed_process",
    "spawn_pty",
    "spawn_ssh_pty",
]
