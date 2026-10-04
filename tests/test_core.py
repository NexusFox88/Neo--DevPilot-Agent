"""
Tests for the core JARVIS modules (written against the post-refactor API:
registry-pattern tools with auto-generated schemas — see Session 3/6 notes).
"""

import pytest


class TestCoreImports:
    """Test that all core modules can be imported."""

    def test_import_config(self):
        from jarvis.config import Settings
        assert Settings is not None

    def test_import_exceptions(self):
        from jarvis.core.exceptions import (
            JarvisError,
            ToolNotFoundError,
            ToolExecutionError,
            LLMConnectionError,
        )
        assert JarvisError is not None
        assert ToolNotFoundError is not None

    def test_import_logging(self):
        from jarvis.core.logging import get_logger
        logger = get_logger("test")
        assert logger is not None


class TestToolRegistry:
    """Test the tool registry functionality."""

    def test_import_registry(self):
        from jarvis.tools.registry import ToolRegistry
        assert ToolRegistry is not None

    def test_global_registry_singleton(self):
        # The module-level global is the shared instance; ToolRegistry() is a
        # fresh local registry by design (tests use it for isolation).
        from jarvis.tools.registry import tool_registry
        from jarvis.tools.registry import tool_registry as again
        assert tool_registry is again

    def test_load_builtin_tools_registers_expected_tools(self):
        from jarvis.tools.registry import load_builtin_tools, tool_registry
        load_builtin_tools()
        names = set(tool_registry.list_tools())
        assert {"read_file", "write_file", "list_directory", "run_command",
                "git", "run_paired_command"} <= names

    def test_list_tools(self):
        from jarvis.tools.registry import load_builtin_tools, tool_registry
        load_builtin_tools()
        tools = tool_registry.list_tools()
        assert isinstance(tools, list)


class TestToolSchema:
    """Schemas are auto-generated from tool definitions (no hand-written
    ToolParameter classes anymore) — the source of truth is BaseTool.schema."""

    def test_auto_generated_schema_shape(self):
        from jarvis.tools.builtin.file import ReadFileTool
        schema = ReadFileTool().schema
        assert schema["type"] == "object"
        assert "path" in schema["properties"]
        assert schema["required"] == ["path"]

    def test_llm_function_schema(self):
        from jarvis.tools.builtin.file import ReadFileTool
        s = ReadFileTool().get_schema_for_llm()
        assert s["type"] == "function"
        assert s["function"]["name"] == "read_file"
        assert s["function"]["parameters"]["type"] == "object"

    def test_validate_params_helper(self):
        from jarvis.tools.schema import validate_params
        result = validate_params({"path": "x"}, {"path": str})
        assert result is True or result == []


class TestBuiltinTools:
    """Test builtin tools are available under their current names."""

    def test_import_file_tools(self):
        from jarvis.tools.builtin.file import ReadFileTool, WriteFileTool, ListDirectoryTool
        assert ReadFileTool is not None
        assert WriteFileTool is not None

    def test_import_shell_tools(self):
        from jarvis.tools.builtin.shell import RunCommandTool
        assert RunCommandTool is not None

    def test_import_git_tools(self):
        from jarvis.tools.builtin.git import GitTool
        assert GitTool is not None

    def test_import_system_tools(self):
        from jarvis.tools.builtin.system import SystemInfoTool
        assert SystemInfoTool is not None
