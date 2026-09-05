"""
Typed agent protocol — parse, don't validate.

The LLM is an external system: its output is as untrusted as a form POST.
Every response is parsed ONCE at this boundary into a tagged union, and
nothing downstream re-guesses structure with regexes.

Union members:

    ToolCall      the model wants to invoke a tool
    FinalAnswer   the model is done and answering the user
    Malformed     the model attempted the protocol and failed —
                  feed `reason` back as an observation so it can correct

Total-function rule for text parsing:
  - plain prose (no JSON at all)          -> FinalAnswer (legitimate answer)
  - JSON-ish text with no valid action    -> Malformed (protocol attempt failed)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, NoReturn, Union

__all__ = [
    "ToolCall",
    "FinalAnswer",
    "Malformed",
    "AgentMessage",
    "StepKind",
    "assert_never",
    "parse_agent_text",
    "parse_api_tool_calls",
    "first_json_object",
]


# ═══════════════════════════════════════════════════════════════════
# Tagged union: one agent decision
# ═══════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class ToolCall:
    """The model wants to invoke a tool."""

    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class FinalAnswer:
    """The model is done and answering the user directly."""

    answer: str


@dataclass(frozen=True)
class Malformed:
    """The model attempted the protocol but produced unusable output.

    `reason` is safe to send back to the model as a corrective observation.
    """

    raw: str
    reason: str


AgentMessage = Union[ToolCall, FinalAnswer, Malformed]

#: Tag values for AgentStep.type — a closed set, checked by Literal.
StepKind = Literal[
    "thinking",
    "tool_call",
    "tool_result",
    "final_answer",
    "error",
]


def assert_never(value: NoReturn) -> NoReturn:
    """Exhaustiveness guard for `match` over unions."""
    raise AssertionError(f"Unhandled variant: {value!r}")


# ═══════════════════════════════════════════════════════════════════
# Text-mode parsing (JSON protocol in free text)
# ═══════════════════════════════════════════════════════════════════

_FENCED = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```")
_DECODER = json.JSONDecoder()


def _candidate_texts(text: str) -> list[str]:
    """Whole text first, then fenced blocks — in decreasing confidence."""
    candidates = [text]
    for match in _FENCED.finditer(text):
        candidates.append(match.group(1))
    return candidates


def _iter_json_objects(text: str):
    """Yield every JSON object decodable from `text`, left to right.

    Uses raw_decode at each '{' so nested braces are handled correctly
    (replaces the old single-nesting-level regex).
    """
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _end = _DECODER.raw_decode(text, i)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def _as_message(data: Any) -> AgentMessage | None:
    """Map a decoded JSON value to the union, or None if not an action."""
    if not isinstance(data, dict):
        return None
    action = data.get("action")

    if action == "tool_call":
        tool = data.get("tool")
        args = data.get("args", {})
        if not isinstance(tool, str) or not tool.strip():
            return Malformed(json.dumps(data), "tool_call is missing a 'tool' name")
        if not isinstance(args, dict):
            return Malformed(json.dumps(data), "tool_call 'args' must be an object")
        return ToolCall(tool=tool.strip(), args=args)

    if action == "final_answer":
        answer = data.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            return Malformed(json.dumps(data), "final_answer is missing 'answer' text")
        return FinalAnswer(answer=answer)

    return None


def parse_agent_text(text: str) -> AgentMessage:
    """Parse a free-text LLM response into exactly one AgentMessage."""
    raw = (text or "").strip()
    if not raw:
        return Malformed("", "response was empty")

    # 1) Whole text / fenced blocks as complete JSON documents.
    for candidate in _candidate_texts(raw):
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        message = _as_message(data)
        if message is not None:
            return message

    # 2) Scan for the first decodable action object anywhere in the text.
    for obj in _iter_json_objects(raw):
        message = _as_message(obj)
        if message is not None:
            return message

    # 3) No parseable action. Prose is a legitimate answer; anything
    #    JSON-ish that failed to parse is a protocol error the model
    #    should be told about.
    if "{" in raw:
        return Malformed(raw, "found JSON-like text but no valid {\"action\": ...} object")
    return FinalAnswer(raw)


def first_json_object(text: str) -> dict[str, Any] | None:
    """First decodable JSON object in `text`, or None. Nesting-safe."""
    for obj in _iter_json_objects(text):
        return obj
    return None


# ═══════════════════════════════════════════════════════════════════
# API-mode parsing (native OpenAI-style tool_calls)
# ═══════════════════════════════════════════════════════════════════


def parse_api_tool_calls(message: dict[str, Any]) -> AgentMessage:
    """Parse an OpenAI-style assistant message with native tool_calls.

    `message` is the `choices[0].message` object. The loop executes one
    tool per step by design, so the first call wins.
    """
    tool_calls = message.get("tool_calls") or []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments", "{}")

        # Some models express "I'm done" as a native function call named
        # final_answer — that is an ANSWER, not a tool invocation.
        if isinstance(name, str) and name.strip().lower() == "final_answer":
            if isinstance(arguments, str):
                try:
                    args = json.loads(arguments) if arguments.strip() else {}
                except json.JSONDecodeError:
                    args = {}
            else:
                args = arguments if isinstance(arguments, dict) else {}
            answer_text = str(args.get("answer") or "").strip()
            if not answer_text:
                answer_text = str(message.get("content") or "").strip()
            return FinalAnswer(answer=answer_text)

        if not isinstance(name, str) or not name.strip():
            return Malformed(json.dumps(message), "tool_call is missing a function name")

        # The wire format carries arguments as a JSON *string*.
        if isinstance(arguments, str):
            try:
                args = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError as e:
                return Malformed(
                    json.dumps(message),
                    f"arguments for '{name}' are not valid JSON: {e}",
                )
        elif isinstance(arguments, dict):
            args = arguments
        else:
            return Malformed(json.dumps(message), f"arguments for '{name}' must be an object")

        if not isinstance(args, dict):
            return Malformed(json.dumps(message), f"arguments for '{name}' must be an object")

        return ToolCall(tool=name.strip(), args=args)

    # No native tool calls — fall through to text parsing by the caller.
    return FinalAnswer(message.get("content") or "")
