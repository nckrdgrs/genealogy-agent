"""LLM layer (SPEC §9). Model + endpoint are configured in code here.

Only ``genealogy_agent.llm.client`` talks HTTP to an LLM. No other
module in the package imports an LLM SDK or httpx for LLM purposes.
"""

from genealogy_agent.llm.client import (
    FakeLLMClient,
    LLMClient,
    LLMError,
    LLMToolCall,
    OpenAICompatibleClient,
    ToolChatResponse,
    build_llm_client,
)
from genealogy_agent.llm.config import DEFAULT_LLM_CONFIG, LLMConfig, get_llm_config

__all__ = [
    "DEFAULT_LLM_CONFIG",
    "FakeLLMClient",
    "LLMClient",
    "LLMConfig",
    "LLMError",
    "LLMToolCall",
    "ToolChatResponse",
    "OpenAICompatibleClient",
    "build_llm_client",
    "get_llm_config",
]
