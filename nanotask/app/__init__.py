"""Layer 3: SDK-first composition, execution backends, profiles, and multi-host supervision."""

from nanotask.app.acp_driver import AcpRunDriver, PermissionMode
from nanotask.app.builder import Harness, HarnessBuilder
from nanotask.app.config import (
    AcpConfig,
    AcpPermissionMode,
    AppConfig,
    BudgetConfig,
    ContextConfig,
    ExecutionMode,
    HostConfig,
    McpToolScope,
    ProviderConfig,
    load_config,
)
from nanotask.app.execution import LiveControlAdapter, RunExecutor
from nanotask.app.handle import RunHandle
from nanotask.app.hosts import HostRegistry, HostStatus
from nanotask.app.presets import acp_harness, coding_harness, minimal_harness
from nanotask.app.profile import BootstrapCallback, BootstrapResult, HarnessProfile
from nanotask.app.supervisor import RunSupervisor, WorkspaceBusyError, WorkspaceGuard

__all__ = [
    "AcpConfig",
    "AcpPermissionMode",
    "AcpRunDriver",
    "AppConfig",
    "BootstrapCallback",
    "BootstrapResult",
    "BudgetConfig",
    "ContextConfig",
    "ExecutionMode",
    "Harness",
    "HarnessBuilder",
    "HarnessProfile",
    "HostConfig",
    "HostRegistry",
    "HostStatus",
    "LiveControlAdapter",
    "McpToolScope",
    "PermissionMode",
    "ProviderConfig",
    "RunExecutor",
    "RunHandle",
    "RunSupervisor",
    "WorkspaceBusyError",
    "WorkspaceGuard",
    "acp_harness",
    "coding_harness",
    "load_config",
    "minimal_harness",
]
