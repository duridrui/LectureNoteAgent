"""설정에서 고른 모델로 LLM 클라이언트를 만든다."""

from __future__ import annotations

from ..settings import MODEL_LABELS, Settings
from .base import LLMClient, LLMError, LLMReply, Message, ToolCall, ToolSpec, Usage

__all__ = ["LLMClient", "LLMError", "LLMReply", "Message", "ToolCall", "ToolSpec", "Usage", "make_client"]


def make_client(settings: Settings, model: str | None = None) -> LLMClient:
    """model 을 주면 설정에 저장된 기본 모델 대신 그 모델로 만든다(화면에서 고른 모델)."""
    choice = model or settings.model
    if choice == "claude":
        from .claude import ClaudeClient
        return ClaudeClient(settings.claude_api_key, settings.claude_model, MODEL_LABELS["claude"])
    if choice == "groq":
        from .openai_compat import groq_client
        return groq_client(settings.groq_api_key, settings.groq_model)
    if choice == "ollama":
        from .openai_compat import ollama_client
        return ollama_client(settings.ollama_url, settings.ollama_model)
    raise LLMError("bad_request", f"모르는 모델: {choice}")
