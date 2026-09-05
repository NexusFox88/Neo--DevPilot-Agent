"""
Base tool abstraction for JARVIS.

All tools must inherit from BaseTool and implement the execute method.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar, Union

from jarvis.core.constants import RiskLevel
from jarvis.core.logging import get_logger

logger = get_logger("jarvis.tools.base")


@dataclass
class ToolSuccess:
    """The tool succeeded and produced output."""

    output: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolFailure:
    """The tool failed with a reason."""

    error: str
    output: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


#: Sum type for tool outcomes — pattern-match on the class, never on strings.
ToolOutcome = Union[ToolSuccess, ToolFailure]


@dataclass
class ToolResult:
    """
    Result of a tool execution.

    Internally a sum type: `error is None` means success, so a result can
    never be simultaneously "success" and carry an error, and `status` is
    derived rather than stored. Construct via `ToolResult.success()` /
    `ToolResult.failure()`, or read `.outcome` for union-style matching.
    """

    output: Any = None
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.metadata.setdefault("timestamp", datetime.now(timezone.utc).isoformat())

    # ── Constructors (the only sanctioned ways to build a result) ──

    @classmethod
    def success(cls, output: Any, **metadata) -> "ToolResult":
        """Create a successful result."""
        return cls(output=output, error=None, metadata=metadata)

    @classmethod
    def failure(cls, error: str, **metadata) -> "ToolResult":
        """Create a failed result."""
        if not isinstance(error, str) or not error:
            error = "Unknown error"
        return cls(output=None, error=error, metadata=metadata)

    # ── Derived views ──

    @property
    def status(self) -> str:
        """Derived: 'success' when there is no error, else 'error'."""
        return "success" if self.error is None else "error"

    @property
    def is_success(self) -> bool:
        return self.error is None

    @property
    def is_error(self) -> bool:
        return self.error is not None

    @property
    def outcome(self) -> ToolOutcome:
        """The union view: match with isinstance(outcome, ToolSuccess)."""
        if self.error is None:
            return ToolSuccess(output=self.output, metadata=self.metadata)
        return ToolFailure(error=self.error, output=self.output, metadata=self.metadata)

    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "status": self.status,
            "output": self.output,
            "error": self.error,
            "metadata": self.metadata,
        }


class BaseTool(ABC):
    """
    Abstract base class for all JARVIS tools.

    Every tool must define:
    - name: Unique identifier for the tool
    - description: Human-readable description
    - schema: JSON Schema for parameters
    - execute(): Async method to run the tool

    Optional:
    - risk_level: Risk level (default: MEDIUM)
    - requires_approval: Whether to always ask for approval
    - timeout: Default timeout in seconds
    """

    # Class-level attributes (must be overridden)
    name: ClassVar[str]
    description: ClassVar[str]
    schema: ClassVar[dict]

    # Optional class-level attributes
    risk_level: ClassVar[RiskLevel] = RiskLevel.MEDIUM
    requires_approval: ClassVar[bool] = False
    timeout: ClassVar[int] = 30

    def __init__(self):
        self.logger = get_logger(f"jarvis.tools.{self.name}")

    @abstractmethod
    async def execute(self, params: dict) -> ToolResult:
        """
        Execute the tool with the given parameters.

        Args:
            params: Dictionary of parameters matching the tool's schema

        Returns:
            ToolResult with the outcome of the execution
        """
        pass

    def validate_params(self, params: dict) -> list[str]:
        """
        Validate parameters against the tool's schema.

        Args:
            params: Parameters to validate

        Returns:
            List of validation error messages (empty if valid)
        """
        from jarvis.tools.schema import validate_params
        return validate_params(params, self.schema)

    def get_schema_for_llm(self) -> dict:
        """
        Get the tool schema in OpenAI function calling format.

        Returns:
            Dictionary suitable for LLM function calling
        """
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.schema,
            }
        }

    def __repr__(self) -> str:
        return f"<Tool:{self.name} risk={self.risk_level.name}>"


class ToolContext:
    """
    Context passed to tools during execution.

    Contains information about the current execution environment.
    """

    def __init__(
        self,
        working_dir: str | None = None,
        env_vars: dict[str, str] | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
    ):
        self.working_dir = working_dir
        self.env_vars = env_vars or {}
        self.task_id = task_id
        self.session_id = session_id

    def to_dict(self) -> dict:
        return {
            "working_dir": self.working_dir,
            "task_id": self.task_id,
            "session_id": self.session_id,
        }


__all__ = ["BaseTool", "ToolResult", "ToolOutcome", "ToolSuccess", "ToolFailure", "ToolContext"]
