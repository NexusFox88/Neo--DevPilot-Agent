"""
System telemetry for the WebSocket-paired laptop agent.

Uses the agent's dedicated `telemetry_request` channel — CPU, memory,
disk, top processes — with NO shell command involved. This replaces the
old planner behavior of generating a `powershell ... | Select ...`
command, which both required an interpreter shell and used pipes.
"""

from __future__ import annotations

from typing import ClassVar

from jarvis.core.constants import RiskLevel
from jarvis.core.logging import get_logger
from jarvis.devices.agent_registry import get_agent_registry, is_agent_unavailable
from jarvis.execution_context import get_pairing_code
from jarvis.security.audit import audit_log
from jarvis.tools.base import BaseTool, ToolResult
from jarvis.tools.registry import tool_registry

logger = get_logger("jarvis.tools.paired_system_info")


@tool_registry.register
class PairedSystemInfoTool(BaseTool):
    """Get system telemetry (CPU/memory/disk/processes) from the paired laptop."""

    name: ClassVar[str] = "paired_system_info"
    description: ClassVar[str] = (
        "Get a system health snapshot from the paired laptop: CPU load, memory, "
        "disk usage and top processes. Read-only, no command execution."
    )
    risk_level: ClassVar[RiskLevel] = RiskLevel.LOW
    timeout: ClassVar[int] = 30

    schema: ClassVar[dict] = {
        "type": "object",
        "properties": {},
    }

    async def execute(self, params: dict) -> ToolResult:
        code = get_pairing_code()
        if not code:
            return ToolResult.failure(
                "No pairing context: run via Mission/Autonomous with a pairing code."
            )

        audit_log("paired_system_info", pairing_code=code, success=None)
        raw = await get_agent_registry().send_agent_request(
            code, {"type": "telemetry_request"}, wait_timeout=25
        )

        if is_agent_unavailable(raw):
            return ToolResult.failure(raw.get("error") or "Paired laptop offline")

        if not raw.get("success"):
            return ToolResult.failure(raw.get("error") or "Telemetry request failed")

        telemetry = {
            key: raw.get(key)
            for key in (
                "cpu_percent", "memory_percent", "disk_percent",
                "hostname", "platform", "top_processes",
            )
            if key in raw
        }
        return ToolResult.success(telemetry)


__all__ = ["PairedSystemInfoTool"]
