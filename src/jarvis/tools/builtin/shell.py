"""
Shell command execution tool.

Security model (parse, don't validate):
  1. The command is parsed by `assess_agent_command` into an argv —
     shell metacharacters are rejected, the base command must be
     allowlisted, and a leading `cd <dir> &&` becomes a structured cwd.
  2. Execution uses subprocess WITHOUT a shell, on the parsed argv.
     The executable is resolved via `shutil.which` so Windows `.cmd`
     shims (npm, code, ...) are found safely.

There is deliberately no `shell=True` path left in this file.
"""

import asyncio
import os
import platform
import shutil
import subprocess
from typing import ClassVar

from jarvis.tools.base import BaseTool, ToolResult
from jarvis.tools.registry import tool_registry
from jarvis.core.constants import RiskLevel, DEFAULT_COMMAND_TIMEOUT
from jarvis.core.logging import get_logger
from jarvis.security.command_policy import assess_agent_command
from jarvis.security.audit import audit_log

logger = get_logger("jarvis.tools.shell")

IS_WINDOWS = platform.system() == "Windows"
PLATFORM = "windows" if IS_WINDOWS else "posix"

# Extra PATH entries where Windows keeps tool shims (npm, code, git...).
_EXTRA_PATH_DIRS = [
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\bin"),
    os.path.expandvars(r"%ProgramFiles%\Microsoft VS Code\bin"),
    os.path.expandvars(r"%ProgramFiles%\Git\cmd"),
    os.path.expandvars(r"%ProgramFiles%\nodejs"),
    os.path.expandvars(r"%APPDATA%\npm"),
]


@tool_registry.register
class RunCommandTool(BaseTool):
    """Execute a shell command (parsed, allowlisted, no shell interpreter)."""

    name: ClassVar[str] = "run_command"
    description: ClassVar[str] = (
        "Execute a shell command. One command per call — chaining (&, &&, |, ;) "
        "is rejected; use the `cwd` parameter instead of cd. "
        "Commands are parsed and validated against an allowlist."
    )
    risk_level: ClassVar[RiskLevel] = RiskLevel.MEDIUM
    timeout: ClassVar[int] = DEFAULT_COMMAND_TIMEOUT

    schema: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The command to execute, e.g. \"npm test\"",
            },
            "cwd": {
                "type": "string",
                "description": "Working directory for the command (optional)",
            },
            "timeout": {
                "type": "integer",
                "description": "Timeout in seconds (default: 60)",
                "minimum": 1,
                "maximum": 600,
            },
        },
        "required": ["command"],
    }

    async def execute(self, params: dict) -> ToolResult:
        command = (params.get("command") or "").strip()
        cwd_param = params.get("cwd")
        timeout = params.get("timeout", self.timeout)

        decision, parsed = assess_agent_command(command, PLATFORM)
        if not decision.allowed or parsed is None:
            audit_log("run_command_blocked", detail={"command": command, "reason": decision.reason}, success=False)
            return ToolResult.failure(decision.reason or "Command not allowed")

        # Resolve the executable without a shell. `shutil.which` honors
        # PATHEXT on Windows, so npm.cmd / code.cmd are found correctly.
        resolved = self._resolve_executable(parsed.argv[0])
        if resolved is None:
            return ToolResult.failure(
                f"Executable not found on PATH: {parsed.argv[0]}"
            )

        cwd = parsed.cwd or cwd_param
        if cwd:
            cwd = os.path.expanduser(cwd)
            if not os.path.isdir(cwd):
                return ToolResult.failure(f"Directory not found: {cwd}")

        argv = [resolved, *parsed.argv[1:]]
        logger.info("Executing: %s (cwd=%s)", subprocess.list2cmdline(argv) if IS_WINDOWS else " ".join(argv), cwd)
        audit_log("run_command_exec", detail={"argv": argv[:12], "cwd": cwd, "risk": decision.risk}, success=None)

        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._run_argv, argv, cwd),
                timeout=timeout,
            )
            return result
        except asyncio.TimeoutError:
            return ToolResult.failure(
                f"Command timed out after {timeout}s",
                command=command,
                timeout=timeout,
            )
        except Exception as e:
            logger.exception("Command execution failed: %s", e)
            return ToolResult.failure(str(e), command=command)

    def _resolve_executable(self, name: str) -> str | None:
        """Find the executable safely (no shell lookup)."""
        if os.path.sep in name or (IS_WINDOWS and "/" in name):
            # Explicit path — trust it only if it exists.
            expanded = os.path.expanduser(name)
            if os.path.isfile(expanded):
                return expanded
            return None

        hit = shutil.which(name)
        if hit:
            return hit

        # Retry against the augmented PATH (VS Code bin, npm dir, ...).
        path_value = os.environ.get("PATH", "")
        for extra in _EXTRA_PATH_DIRS:
            if os.path.isdir(extra) and extra not in path_value:
                hit = shutil.which(name, path=os.pathsep.join([extra, path_value]))
                if hit:
                    return hit
        return None

    def _run_argv(self, argv: list[str], cwd: str | None) -> ToolResult:
        """Run the parsed argv directly — never through a shell."""
        env = os.environ.copy()
        if IS_WINDOWS:
            path_value = env.get("PATH", "")
            for extra in _EXTRA_PATH_DIRS:
                if os.path.isdir(extra) and extra not in path_value:
                    path_value = f"{extra};{path_value}"
            env["PATH"] = path_value

        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            shell=False,
        )

        stdout = result.stdout.strip() if result.stdout else ""
        stderr = result.stderr.strip() if result.stderr else ""

        if result.returncode == 0:
            return ToolResult.success(
                stdout or "(no output)",
                exit_code=result.returncode,
                stderr=stderr if stderr else None,
            )
        return ToolResult.failure(
            stderr or stdout or f"Command failed with exit code {result.returncode}",
            exit_code=result.returncode,
            stdout=stdout,
        )


__all__ = ["RunCommandTool"]
