"""Ollama provider seam."""

from .openai_compatible import OpenAICompatibleProvider


class OllamaProvider(OpenAICompatibleProvider):
    provider_name = "ollama"
