"""
ToolInvoker — the single gate every tool execution passes through.

Before this existed, the ReAct loop called `tool.execute(args)` directly:
no schema validation, no risk check, no capability check, no audit.
The plan executor had its own half of the checks. Two paths, drifting.

Now there is one total function:

    invoke(tool_name, args) -> ToolResult

which always returns a ToolResult describing exactly what happened:
unknown tool, invalid arguments, capability denied, timeout, or the
tool's own outcome. No exceptions cross this boundary.
"""

from __future__ import annotations

import asyncio
from typing import Any

from jarvis.core.constants import RiskLevel
from jarvis.core.logging import get_logger
from jarvis.execution_context import get_pairing_code, get_capabilities
from jarvis.security.audit import audit_log
from jarvis.tools.base import ToolResult
from jarvis.tools.registry import ToolRegistry, tool_registry

logger = get_logger("jarvis.agent.invoker")

#: Tools that operate on the paired laptop and therefore require an
#: active pairing context with the matching capabilities.
PAIRED_TOOLS = {
    "run_paired_command": {"shell", "git"},
    "paired_read_file": {"read_fs"},
    "paired_write_file": {"write_fs"},
    "paired_list_directory": {"read_fs"},
}

#: Local filesystem/shell tools. In a PAIRED session the target machine is
#: the laptop, so these are structurally wrong (they would act on the
#: server): the ReAct loop hides them from the model, and the invoker
#: denies them with a pointer at the paired equivalent if the model tries
#: one anyway. Values = the replacement to suggest.
PAIRED_SESSION_LOCAL_TOOLS = {
    "run_command": "run_paired_command",
    "list_directory": "paired_list_directory",
    "read_file": "paired_read_file",
    "write_file": "paired_write_file",
    "git": "run_paired_command (git ...)",
    "vscode": "run_paired_command (code ...)",
    "docker": "run_paired_command (docker ...)",
    "process": "paired_system_info",
    "read_logs": "run_paired_command",
    "system_info": "paired_system_info",
}

#: Capabilities a LOCAL tool needs based on its risk class. Local
#: command content is already gated by the command policy; capabilities
#: scope the paired laptop, so only shell-class local tools need a cap.
_RISK_CAPABILITY = {
    RiskLevel.HIGH: frozenset({"shell"}),
}


class ToolInvoker:
    """Validate → authorize → execute → audit. One path for every caller."""

    def __init__(self, registry: ToolRegistry | None = None):
        self.registry = registry or tool_registry

    async def invoke(
        self,
        tool_name: str,
        args: dict[str, Any],
        timeout: int = 60,
    ) -> ToolResult:
        if not tool_name or not isinstance(tool_name, str):
            return ToolResult.failure("Tool name must be a non-empty string")

        if not self.registry.has(tool_name):
            available = ", ".join(sorted(self.registry.list_tools()))
            return ToolResult.failure(
                f"Tool '{tool_name}' not found. Available tools: {available}"
            )

        tool = self.registry.get(tool_name)

        # 1. Parse boundary: validate arguments against the tool's schema.
        errors = tool.validate_params(args)
        if errors:
            return ToolResult.failure(
                f"Invalid arguments for '{tool_name}': {'; '.join(errors)}"
            )

        # 2. Authorization: pairing + capability checks.
        denied = self._check_authorization(tool_name, tool.risk_level)
        if denied is not None:
            audit_log(
                "tool_denied",
                detail={"tool": tool_name, "reason": denied},
                success=False,
            )
            return ToolResult.failure(denied)

        # 3. CRITICAL-risk tools are refused outright in agent sessions —
        #    no agent path today legitimately needs them.
        if tool.risk_level >= RiskLevel.CRITICAL:
            audit_log(
                "tool_denied",
                detail={"tool": tool_name, "reason": "critical risk tool in agent session"},
                success=False,
            )
            return ToolResult.failure(
                f"Tool '{tool_name}' is critical-risk and cannot be run by the agent."
            )

        # 4. Execute with a hard timeout; outcomes are values, not exceptions.
        audit_log(
            "tool_exec",
            detail={"tool": tool_name, "risk": tool.risk_level.name},
            success=None,
        )
        try:
            result = await asyncio.wait_for(tool.execute(args), timeout=timeout)
        except asyncio.TimeoutError:
            return ToolResult.failure(f"Tool '{tool_name}' timed out after {timeout}s")
        except Exception as e:  # tools must not take the loop down
            logger.warning("Tool execution error: %s(%r) -> %s", tool_name, args, e)
            return ToolResult.failure(f"Tool '{tool_name}' raised: {e}")

        return result if isinstance(result, ToolResult) else ToolResult.success(result)

    def _check_authorization(self, tool_name: str, risk_level: RiskLevel) -> str | None:
        """Return a denial reason, or None when authorized."""
        caps = get_capabilities()
        pairing_code = get_pairing_code()

        # Paired session: local execution tools act on the WRONG machine.
        if pairing_code and tool_name in PAIRED_SESSION_LOCAL_TOOLS:
            return (
                f"This is a paired session targeting the laptop — local tool "
                f"'{tool_name}' would run on the server instead. "
                f"Use '{PAIRED_SESSION_LOCAL_TOOLS[tool_name]}' with the "
                "laptop's absolute paths."
            )

        required = PAIRED_TOOLS.get(tool_name)
        if required is not None:
            if not pairing_code:
                return (
                    f"Tool '{tool_name}' requires an active paired laptop session "
                    "(no pairing context)."
                )
            missing = required - caps
            if missing:
                return (
                    f"Tool '{tool_name}' requires capabilities: "
                    f"{', '.join(sorted(missing))}"
                )
            return None

        needed = _RISK_CAPABILITY.get(risk_level, frozenset())
        missing = needed - caps
        if missing:
            return (
                f"Tool '{tool_name}' (risk {risk_level.name}) requires "
                f"capabilities: {', '.join(sorted(missing))}"
            )
        return None


__all__ = ["ToolInvoker", "PAIRED_TOOLS"]
