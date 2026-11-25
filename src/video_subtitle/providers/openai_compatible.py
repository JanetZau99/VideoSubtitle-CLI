"""Adapter base for OpenAI-compatible chat completion APIs."""

from typing import List, Mapping

from .base import TranslationProvider


class OpenAICompatibleProvider(TranslationProvider):
    """Shared contract for OpenAI, DeepSeek and local compatible services.

    Network transport remains in the CLI during this migration; this class
    documents the seam and is the target for the next extraction step.
    """

    provider_name = "compatible"

    def translate(
        self,
        batch: List[Mapping[str, str]],
        context: str = "",
        glossary: str = "",
    ) -> List[str]:
        raise NotImplementedError("Use the configured HTTP transport during migration")
