"""
ReAct Agent Loop — Reasoning + Acting with tool calling.

Implements an iterative agent loop where the LLM decides at each step
whether to call a tool or produce a final answer. Streams steps as they
happen for real-time UI feedback.

Design rules (parse, don't validate):
  - The LLM is an external system. Responses are parsed ONCE into the
    AgentMessage union (agent.types) — either via native tool_calls when
    the provider supports them, or via the typed text parser otherwise.
  - Malformed protocol output is fed BACK to the model as an observation
    so it can correct itself; it is never silently treated as an answer.
  - Every tool execution goes through ToolInvoker: schema validation,
    capability check, risk policy, audit log, timeout.
  - Tool descriptions are generated from the registry schemas — there is
    no hand-maintained copy to drift.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

from jarvis.agent.invoker import ToolInvoker, PAIRED_SESSION_LOCAL_TOOLS
from jarvis.agent.types import (
    AgentMessage,
    FinalAnswer,
    Malformed,
    StepKind,
    ToolCall,
    assert_never,
    parse_agent_text,
    parse_api_tool_calls,
)
from jarvis.core.logging import get_logger
from jarvis.tools.registry import ToolRegistry, tool_registry

logger = get_logger("jarvis.agent.react_loop")

#: Observations are truncated to keep context bounded; the tool_result
#: event itself still carries the full payload for the UI.
MAX_OBSERVATION_CHARS = 8000

#: Consecutive malformed responses tolerated before giving up on the
#: protocol and treating the text as a best-effort answer.
MAX_MALFORMED_STREAK = 2


def _infer_home_dir(workspace_root: str) -> str | None:
    """Infer user home directory from a workspace path like C:\\Users\\Name\\... or /home/name/..."""
    import re
    # Windows: C:\Users\Username\...
    m = re.match(r"([A-Za-z]:\\Users\\[^\\]+)", workspace_root)
    if m:
        return m.group(1)
    # Linux/Mac: /home/username/... or /Users/username/...
    m = re.match(r"(/(?:home|Users)/[^/]+)", workspace_root)
    if m:
        return m.group(1)
    return None


@dataclass
class AgentStep:
    """One step in the ReAct loop. `type` is a closed set (StepKind)."""

    step_number: int
    type: StepKind  # thinking, tool_call, tool_result, final_answer, error
    content: str = ""
    tool_name: Optional[str] = None
    tool_args: Optional[dict] = None
    tool_result: Optional[Any] = None
    duration_ms: int = 0
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        d = {
            "step_number": self.step_number,
            "type": self.type,
            "content": self.content,
            "timestamp": self.timestamp,
        }
        if self.tool_name:
            d["tool_name"] = self.tool_name
        if self.tool_args is not None:
            d["tool_args"] = self.tool_args
        if self.tool_result is not None:
            d["tool_result"] = self.tool_result
        if self.duration_ms:
            d["duration_ms"] = self.duration_ms
        return d


REACT_SYSTEM_PROMPT = """You are JARVIS, an AI developer agent with full filesystem access. You MUST use tools to perform actions — NEVER claim you did something without calling the tool.

## Tools:
{tools_compact}

## JSON Response (ONLY valid JSON, nothing else):
Tool call: {{"action": "tool_call", "tool": "<name>", "args": {{...}}}}
Final answer: {{"action": "final_answer", "answer": "<text>"}}

## Critical Rules:
1. To read/write/list files → MUST call the tool. Never say "done" without tool_call first.
2. To run commands → MUST call run_command (or run_paired_command on the paired laptop). Never fabricate output.
3. Use FULL ABSOLUTE paths (from workspace root below).
4. One command per run_command call — chaining (&, |, ;, &&) is rejected. Use flags like --max-count instead of pipes.
5. After tool_result, decide: need more → another tool_call, OR ready → final_answer.
6. Max {max_steps} tool calls.
"""


class ReactAgentLoop:
    """
    ReAct agent loop with tool calling.

    Streams AgentStep events as the loop progresses, allowing real-time
    UI updates on the mobile app.
    """

    def __init__(
        self,
        llm_client,
        registry: ToolRegistry | None = None,
        max_steps: int = 10,
        step_timeout: int = 60,
    ):
        self.llm_client = llm_client
        self.registry = registry or tool_registry
        self.max_steps = max_steps
        self.step_timeout = step_timeout
        self.invoker = ToolInvoker(self.registry)

    def _tools_for(self, context: dict[str, Any] | None) -> list[dict]:
        """Tool payload for THIS session, from the registry (single source).

        Paired sessions hide local filesystem/shell tools: they act on the
        server while the user's target is the laptop — the model calling
        `list_directory` with a laptop path was a real production bug.
        """
        payload = self.registry.get_schemas_for_llm()
        if context and context.get("pairing_code"):
            return [
                t for t in payload
                if t.get("function", {}).get("name") not in PAIRED_SESSION_LOCAL_TOOLS
            ]
        return payload

    def _build_system_prompt(self, context: dict[str, Any] | None = None) -> str:
        """Build system prompt with compact tool list and optional workspace context."""
        tools_compact = self._build_compact_tools(context)
        prompt = REACT_SYSTEM_PROMPT.format(
            tools_compact=tools_compact,
            max_steps=self.max_steps,
        )

        ctx = context or {}

        # Add execution environment info
        workspace_root = ctx.get("workspace_root")
        pairing_code = ctx.get("pairing_code")
        if workspace_root or pairing_code:
            prompt += "\n\n## Execution Environment:"
            if workspace_root:
                prompt += f"\n- Workspace root: {workspace_root}"
                # Infer user home and Desktop from workspace path
                home_dir = _infer_home_dir(workspace_root)
                if home_dir:
                    prompt += f"\n- User home directory: {home_dir}"
                    prompt += f"\n- Desktop path: {home_dir}\\Desktop" if "\\" in workspace_root else f"\n- Desktop path: {home_dir}/Desktop"
            if pairing_code:
                prompt += (
                    "\n- Connected to paired laptop. Target machine is the LAPTOP: "
                    "use paired_read_file / paired_write_file / paired_list_directory "
                    "for files and run_paired_command for commands. Local filesystem "
                    "tools are NOT available in this session."
                )
                try:
                    from jarvis.devices.agent_registry import get_agent_registry
                    agent_reg = get_agent_registry()
                    agent = agent_reg.agents.get(pairing_code)
                    if agent:
                        prompt += f"\n- Platform: {agent.platform}"
                        prompt += f"\n- Hostname: {agent.hostname}"
                except Exception:
                    pass
            else:
                import platform as _platform
                prompt += f"\n- Platform: {_platform.system()} ({_platform.node()})"
                import os as _os
                prompt += f"\n- Home directory: {_os.path.expanduser('~')}"

        # Inject workspace folder context so LLM knows the full project structure
        folder_context = ctx.get("folder_context")
        if folder_context:
            prompt += f"\n\n## Workspace Context (auto-gathered):\n{folder_context}\n\nUse this context to understand the project structure. You can read specific files for details."

        return prompt

    def _build_compact_tools(self, context: dict[str, Any] | None = None) -> str:
        """Build compact tool descriptions FROM THE REGISTRY SCHEMAS.

        Single source of truth: whatever is registered is what the model
        sees — a hand-maintained copy drifts (and had drifted). Local
        tools are omitted in paired sessions (see _tools_for).
        """
        hidden = (
            PAIRED_SESSION_LOCAL_TOOLS
            if context and context.get("pairing_code")
            else frozenset()
        )
        lines = []
        for tool in self.registry.get_all():
            if tool.name in hidden:
                continue
            props = tool.schema.get("properties", {})
            required = set(tool.schema.get("required", []))
            params = ", ".join(
                f"{name}?" if name not in required else name
                for name in props
            )
            desc = (tool.description or "").split(". ")[0]
            lines.append(f"- {tool.name}({params}) — {desc}")
        return "\n".join(lines)

    async def run(
        self,
        user_message: str,
        history: list[dict[str, str]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> AsyncIterator[AgentStep]:
        """
        Run the ReAct loop, yielding AgentStep events as they happen.

        Args:
            user_message: The user's request
            history: Prior conversation messages [{"role": "...", "content": "..."}]
            context: Execution context (workspace_root, pairing_code, etc.)
        """
        context = context or {}
        system_prompt = self._build_system_prompt(context)
        tools_payload = self._tools_for(context)

        messages: list[dict[str, str]] = []
        if history:
            messages.extend(history[-10:])
        messages.append({"role": "user", "content": user_message})

        malformed_streak = 0

        for step_num in range(1, self.max_steps + 1):
            step_start = time.time()

            yield AgentStep(
                step_number=step_num,
                type="thinking",
                content=f"Reasoning about step {step_num}...",
            )

            try:
                response_text, native_response = await asyncio.wait_for(
                    self._chat(messages, system_prompt, tools_payload),
                    timeout=self.step_timeout,
                )
                # Retry once if empty (some models in rotation return empty)
                if not response_text and native_response is None:
                    response_text, native_response = await asyncio.wait_for(
                        self._chat(messages, system_prompt, tools_payload),
                        timeout=self.step_timeout,
                    )
            except asyncio.TimeoutError:
                yield AgentStep(
                    step_number=step_num,
                    type="error",
                    content="LLM response timed out",
                    duration_ms=int((time.time() - step_start) * 1000),
                )
                return
            except Exception as e:
                # Free-tier rotation can land on a dead provider (402
                # billing, 401, 5xx). One retry usually rotates to a
                # healthy one — only give up if it fails twice.
                logger.warning("LLM turn failed (%s); retrying once", e)
                try:
                    response_text, native_response = await asyncio.wait_for(
                        self._chat(messages, system_prompt, tools_payload),
                        timeout=self.step_timeout,
                    )
                except Exception as e2:
                    yield AgentStep(
                        step_number=step_num,
                        type="error",
                        content=f"LLM error: {e2}",
                        duration_ms=int((time.time() - step_start) * 1000),
                    )
                    return

            if not response_text and native_response is None:
                continue

            message = self._parse(response_text, native_response)

            if isinstance(message, ToolCall):
                malformed_streak = 0
                yield AgentStep(
                    step_number=step_num,
                    type="tool_call",
                    tool_name=message.tool,
                    tool_args=message.args,
                )

                result = await self.invoker.invoke(
                    message.tool,
                    message.args,
                    timeout=self.step_timeout,
                )
                elapsed = int((time.time() - step_start) * 1000)

                yield AgentStep(
                    step_number=step_num,
                    type="tool_result",
                    tool_name=message.tool,
                    tool_result=result.to_dict(),
                    duration_ms=elapsed,
                )

                messages.append({
                    "role": "assistant",
                    "content": json.dumps(
                        {"action": "tool_call", "tool": message.tool, "args": message.args}
                    ),
                })
                observation = json.dumps(result.to_dict(), default=str, ensure_ascii=False)
                if len(observation) > MAX_OBSERVATION_CHARS:
                    observation = observation[:MAX_OBSERVATION_CHARS] + "\n... (truncated)"
                messages.append({
                    "role": "user",
                    "content": f"Tool '{message.tool}' returned:\n{observation}",
                })
                continue

            if isinstance(message, FinalAnswer):
                yield AgentStep(
                    step_number=step_num,
                    type="final_answer",
                    content=message.answer,
                    duration_ms=int((time.time() - step_start) * 1000),
                )
                return

            if isinstance(message, Malformed):
                malformed_streak += 1
                if malformed_streak >= MAX_MALFORMED_STREAK:
                    # The model cannot speak the protocol; surface its text
                    # rather than looping forever.
                    yield AgentStep(
                        step_number=step_num,
                        type="final_answer",
                        content=message.raw.strip() or "I could not complete that request.",
                        duration_ms=int((time.time() - step_start) * 1000),
                    )
                    return
                # Corrective observation: tell the model exactly what was
                # wrong so the next attempt can fix it.
                messages.append({"role": "assistant", "content": message.raw[:2000]})
                messages.append({
                    "role": "user",
                    "content": (
                        "Your previous response was not valid JSON for this protocol. "
                        f"Reason: {message.reason}. Respond with ONLY one JSON object: "
                        '{{"action": "tool_call", "tool": "...", "args": {{...}}}} or '
                        '{{"action": "final_answer", "answer": "..."}}'
                    ),
                })
                continue

            assert_never(message)  # exhaustiveness: union is closed

        yield AgentStep(
            step_number=self.max_steps,
            type="error",
            content=f"Reached maximum of {self.max_steps} steps without a final answer. Here's what I found so far based on the tool results above.",
        )

    async def _chat(
        self,
        messages: list[dict[str, str]],
        system: str,
        tools_payload: list[dict] | None = None,
    ) -> tuple[str, object | None]:
        """One LLM turn as (text, native_response_or_None).

        Prefers native tool calling when the client supports it; the
        typed parser handles both shapes afterwards. An empty string with
        a non-None native_response means "tool_calls present, parse them".
        """
        chat_with_tools = getattr(self.llm_client, "chat_with_tools", None)
        if callable(chat_with_tools) and tools_payload:
            response = await chat_with_tools(
                messages=messages,
                system=system,
                tools=tools_payload,
            )
            if getattr(response, "tool_calls", None):
                return "", response
            return response.content or "", None
        return await self.llm_client.chat(messages=messages, system=system), None

    def _parse(self, response_text: str, native_response: object | None) -> AgentMessage:
        """Parse one LLM turn into the AgentMessage union."""
        if native_response is not None and getattr(native_response, "tool_calls", None):
            message = parse_api_tool_calls({"tool_calls": [
                {"id": tc.id, "function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in native_response.tool_calls
            ]})
            if isinstance(message, (ToolCall, Malformed)):
                return message
            # FinalAnswer fallback → parse the content text below.
        return parse_agent_text(response_text)

    async def run_to_completion(
        self,
        user_message: str,
        history: list[dict[str, str]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> str:
        """Non-streaming: runs the full loop and returns the final answer."""
        final = ""
        async for step in self.run(user_message, history=history, context=context):
            if step.type == "final_answer":
                final = step.content
            elif step.type == "error":
                final = f"Error: {step.content}"
        return final or "No response generated."


__all__ = ["ReactAgentLoop", "AgentStep"]
