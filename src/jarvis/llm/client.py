"""
LLM Client abstraction for JARVIS.

Provides a unified interface for the FreeLLM provider.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from jarvis.core.logging import get_logger

logger = get_logger("jarvis.llm.client")


@dataclass
class ChatMessage:
    """A message in a chat conversation."""
    role: str  # "system", "user", "assistant"
    content: str

    def to_dict(self) -> dict:
        return {"role": self.role, "content": self.content}


@dataclass
class ToolCallPayload:
    """One native tool call as returned by an OpenAI-compatible API."""
    id: str = ""
    name: str = ""
    arguments: str = "{}"  # JSON-encoded arguments, per the wire format


@dataclass
class LLMResponse:
    """Response from an LLM.

    Exactly one of the two shapes is meaningful at a time:
      - tool_calls non-empty  -> the model wants tools (content may be empty)
      - content non-empty     -> a text response to parse or show
    """
    content: str
    model: str
    tool_calls: list[ToolCallPayload] = field(default_factory=list)
    usage: dict[str, int] | None = None
    finish_reason: str | None = None

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)

    def to_dict(self) -> dict:
        return {
            "content": self.content,
            "model": self.model,
            "tool_calls": [tc.__dict__ for tc in self.tool_calls],
            "usage": self.usage,
            "finish_reason": self.finish_reason,
        }


class LLMClient(ABC):
    """Abstract base class for LLM clients."""

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        system: str | None = None,
        **kwargs,
    ) -> str:
        pass

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        system: str | None = None,
        **kwargs,
    ) -> AsyncIterator[str]:
        pass

    @abstractmethod
    async def is_available(self) -> bool:
        pass

    @abstractmethod
    async def list_models(self) -> list[str]:
        pass

    async def chat_with_tools(
        self,
        messages: list[dict[str, str]],
        system: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        **kwargs,
    ) -> LLMResponse:
        """Chat with native function calling; every provider can honor this.

        The base implementation degrades to text mode: providers that do
        not support a `tools` parameter still return a valid LLMResponse
        whose `content` the caller parses with the typed agent parser.
        """
        text = await self.chat(messages=messages, system=system, **kwargs)
        return LLMResponse(content=text or "", model=getattr(self, "model", "unknown"))


def create_llm_client(**kwargs) -> LLMClient:
    """Create a FreeLLM client instance."""
    from jarvis.llm.providers.freellm import FreeLLMClient
    return FreeLLMClient(**kwargs)


__all__ = ["LLMClient", "ChatMessage", "LLMResponse", "ToolCallPayload", "create_llm_client"]
