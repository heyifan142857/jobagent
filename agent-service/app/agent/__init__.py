from typing import TYPE_CHECKING

from .registry import ToolRegistry, get_global_registry
from .context import AgentContext
from .context_adapter import ChatContextAdapter, InterviewContext, InterviewContextAdapter
from .multi_agent import MultiAgentOrchestrator
from .runtime import BaseAgentRuntime
from .tool_spec import ToolSpec

__all__ = [
    "ToolRegistry",
    "AgentCore",
    "AgentContext",
    "ToolSpec",
    "BaseAgentRuntime",
    "ChatContextAdapter",
    "InterviewContext",
    "InterviewContextAdapter",
    "get_global_registry",
    "MultiAgentOrchestrator",
]

if TYPE_CHECKING:
    from .core import AgentCore


def __getattr__(name: str):
    """Keep standalone AgentCore imports compatible without loading the legacy planner at startup."""
    if name == "AgentCore":
        from .core import AgentCore

        return AgentCore
    raise AttributeError(name)
