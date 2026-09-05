"""
Boundary tests for the typed agent protocol (agent/types.py).

These lock in the parse-once contract: every LLM response shape maps to
exactly one AgentMessage, and malformed protocol output is distinguishable
from a legitimate prose answer.
"""

import pytest
from jarvis.agent.types import (  # noqa: E402
    FinalAnswer,
    Malformed,
    ToolCall,
    parse_agent_text,
    parse_api_tool_calls,
)


class TestParseAgentText:
    def test_valid_tool_call_json(self):
        msg = parse_agent_text('{"action": "tool_call", "tool": "git", "args": {"operation": "status"}}')
        assert msg == ToolCall(tool="git", args={"operation": "status"})

    def test_valid_final_answer_json(self):
        msg = parse_agent_text('{"action": "final_answer", "answer": "All tests pass."}')
        assert msg == FinalAnswer(answer="All tests pass.")

    def test_markdown_fenced_tool_call(self):
        text = 'Here is my plan:\n```json\n{"action": "tool_call", "tool": "run_command", "args": {"command": "npm test"}}\n```'
        msg = parse_agent_text(text)
        assert msg == ToolCall(tool="run_command", args={"command": "npm test"})

    def test_nested_braces_in_args(self):
        # The old single-nesting regex failed here.
        text = '{"action": "tool_call", "tool": "x", "args": {"a": {"b": {"c": 1}}}}'
        msg = parse_agent_text(text)
        assert msg == ToolCall(tool="x", args={"a": {"b": {"c": 1}}})

    def test_prose_is_final_answer_not_malformed(self):
        msg = parse_agent_text("The build is green, nothing to do.")
        assert msg == FinalAnswer(answer="The build is green, nothing to do.")

    def test_jsonish_garbage_is_malformed(self):
        msg = parse_agent_text('{"action": "tool_call" "tool": git}')
        assert isinstance(msg, Malformed)
        assert msg.reason  # a reason the model can act on

    def test_tool_call_missing_tool_name_is_malformed(self):
        msg = parse_agent_text('{"action": "tool_call", "args": {}}')
        assert isinstance(msg, Malformed)

    def test_tool_call_non_dict_args_is_malformed(self):
        msg = parse_agent_text('{"action": "tool_call", "tool": "git", "args": "status"}')
        assert isinstance(msg, Malformed)

    def test_final_answer_missing_answer_is_malformed(self):
        msg = parse_agent_text('{"action": "final_answer"}')
        assert isinstance(msg, Malformed)

    def test_empty_response_is_malformed(self):
        assert isinstance(parse_agent_text(""), Malformed)
        assert isinstance(parse_agent_text("   "), Malformed)

    def test_trailing_prose_after_json(self):
        # The old greedy \\{[\\s\\S]*\\} regex swallowed this into invalid JSON.
        text = '{"action": "final_answer", "answer": "done"} hope this helps!'
        msg = parse_agent_text(text)
        assert msg == FinalAnswer(answer="done")

    def test_unknown_action_is_not_a_tool_call(self):
        msg = parse_agent_text('{"action": "explode", "code": "rm -rf /"}')
        # Contains braces but no valid action -> Malformed, never executed.
        assert isinstance(msg, Malformed)


class TestParseApiToolCalls:
    def test_native_tool_call(self):
        msg = parse_api_tool_calls({
            "tool_calls": [{
                "id": "call_1",
                "function": {"name": "run_command", "arguments": '{"command": "pytest"}'},
            }]
        })
        assert msg == ToolCall(tool="run_command", args={"command": "pytest"})

    def test_arguments_as_dict(self):
        msg = parse_api_tool_calls({
            "tool_calls": [{"function": {"name": "git", "arguments": {"operation": "log"}}}]
        })
        assert msg == ToolCall(tool="git", args={"operation": "log"})

    def test_invalid_arguments_json_is_malformed(self):
        msg = parse_api_tool_calls({
            "tool_calls": [{"function": {"name": "git", "arguments": "{not json"}}]
        })
        assert isinstance(msg, Malformed)

    def test_missing_name_is_malformed(self):
        msg = parse_api_tool_calls({"tool_calls": [{"function": {"arguments": "{}"}}]})
        assert isinstance(msg, Malformed)

    def test_final_answer_as_native_function_is_an_answer(self):
        # Some free-tier models express completion as a function call named
        # final_answer — must map to FinalAnswer, not "Tool not found".
        msg = parse_api_tool_calls({
            "tool_calls": [{
                "id": "call_9",
                "function": {"name": "final_answer", "arguments": '{"answer": "All done."}'},
            }]
        })
        assert msg == FinalAnswer(answer="All done.")

    def test_final_answer_function_without_args_falls_back_to_content(self):
        msg = parse_api_tool_calls({
            "content": "Done via text.",
            "tool_calls": [{"function": {"name": "final_answer", "arguments": "{}"}}],
        })
        assert msg == FinalAnswer(answer="Done via text.")

    def test_no_tool_calls_is_empty_answer(self):
        msg = parse_api_tool_calls({"content": ""})
        assert msg == FinalAnswer(answer="")
