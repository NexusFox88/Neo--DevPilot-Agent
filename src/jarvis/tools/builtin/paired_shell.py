"""
Execute shell commands on the WebSocket-paired laptop agent.

Security model: the command is LLM-generated, therefore untrusted. It is
parsed and allowlisted by `assess_agent_command` (platform-aware, using
the registered agent's OS). Only a CANONICAL string rebuilt from the
parsed argv is ever sent over the WebSocket — the laptop agent may still
run it through a shell, but every character it receives was emitted by
our canonicalizer, not by the model.
"""

from __future__ import annotations

from typing import Any, ClassVar

from jarvis.tools.base import BaseTool, ToolResult
from jarvis.tools.registry import tool_registry
from jarvis.core.constants import RiskLevel, DEFAULT_COMMAND_TIMEOUT
from jarvis.core.logging import get_logger
from jarvis.execution_context import get_pairing_code, get_capabilities
from jarvis.devices.agent_registry import get_agent_registry
from jarvis.security.command_policy import (
    assess_agent_command,
    canonicalize_for_shell,
)
from jarvis.security.audit import audit_log

logger = get_logger("jarvis.tools.paired_shell")


@tool_registry.register
class RunPairedCommandTool(BaseTool):
    """Run a shell command on the laptop connected with the user's pairing code."""

    name: ClassVar[str] = "run_paired_command"
    description: ClassVar[str] = (
        "Execute a shell command on the paired remote machine. One command per "
        "call — chaining (&, |, ;, &&) is rejected; cd into a directory first "
        "with `cd <dir> && <cmd>` (parsed into a working directory) or use "
        "absolute paths. Commands are parsed and allowlisted before execution."
    )
    risk_level: ClassVar[RiskLevel] = RiskLevel.HIGH
    timeout: ClassVar[int] = DEFAULT_COMMAND_TIMEOUT

    schema: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Command to run on the paired laptop, e.g. \"npm test\"",
            },
            "timeout": {"type": "integer", "minimum": 1, "maximum": 600},
        },
        "required": ["command"],
    }

    async def execute(self, params: dict[str, Any]) -> ToolResult:
        command = (params.get("command") or "").strip()
        timeout = int(params.get("timeout") or self.timeout)
        code = get_pairing_code()
        if not code:
            return ToolResult.failure(
                "No pairing context: open Autonomous/Mission flow with a pairing code."
            )

        caps = get_capabilities()

        registry = get_agent_registry()
        agent = registry.get_agent(code)
        agent_platform = "windows"
        if agent is not None:
            plat = str(getattr(agent, "platform", "") or "").lower()
            if plat and not plat.startswith("win"):
                agent_platform = "posix"

        decision, parsed = assess_agent_command(command, agent_platform)
        if not decision.allowed or parsed is None:
            audit_log(
                "paired_shell_blocked",
                pairing_code=code,
                detail={"command": command, "reason": decision.reason},
                success=False,
            )
            return ToolResult.failure(decision.reason or "Command not allowed")

        # Capability checks on the PARSED decision — these now mean something.
        if not caps & {"shell", "git"}:
            audit_log(
                "paired_shell_blocked",
                pairing_code=code,
                detail={"command": command, "reason": "capability shell/git not granted"},
                success=False,
            )
            return ToolResult.failure("Capability 'shell' or 'git' not granted for this session")

        if decision.risk == "medium" and "write_fs" not in caps:
            audit_log(
                "paired_shell_blocked",
                pairing_code=code,
                detail={"command": command, "reason": "mutating command requires write_fs"},
                success=False,
            )
            return ToolResult.failure("Mutating command requires the write_fs capability")

        if parsed.base_command in ("curl", "wget") and "network" not in caps:
            return ToolResult.failure("Network commands require the network capability")

        canonical = canonicalize_for_shell(parsed)
        audit_log(
            "paired_shell_exec",
            pairing_code=code,
            detail={"command": canonical[:500], "risk": decision.risk},
            success=None,
        )
        try:
            raw = await registry.send_command_to_agent(code, canonical, timeout=timeout)
        except Exception as e:
            logger.exception("Paired command failed")
            audit_log("paired_shell_exec", pairing_code=code, detail={"error": str(e)}, success=False)
            return ToolResult.failure(str(e))

        if raw.get("_offline"):
            return ToolResult.failure(raw.get("error") or "Paired laptop is offline")

        ok = bool(raw.get("success"))  # never default a missing flag to success
        out = {
            "stdout": raw.get("stdout", ""),
            "stderr": raw.get("stderr", ""),
            "exit_code": raw.get("exit_code", -1),
        }
        audit_log("paired_shell_exec", pairing_code=code, detail={"exit_code": out["exit_code"]}, success=ok)
        if ok:
            return ToolResult.success(out)
        err = raw.get("error") or raw.get("stderr") or "Command failed"
        return ToolResult.failure(f"{err} (exit {out['exit_code']})")


__all__ = ["RunPairedCommandTool"]
