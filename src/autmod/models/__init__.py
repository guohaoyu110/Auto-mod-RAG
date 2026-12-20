"""模型相关组件。"""

from __future__ import annotations

from .gateway import (
    ChatMessage,
    ModelGateway,
    OllamaConfig,
    OpenAICompatConfig,
    create_ollama_gateway,
    create_openai_gateway,
)

__all__ = [
    "ChatMessage",
    "ModelGateway",
    "OllamaConfig",
    "OpenAICompatConfig",
    "create_ollama_gateway",
    "create_openai_gateway",
]
