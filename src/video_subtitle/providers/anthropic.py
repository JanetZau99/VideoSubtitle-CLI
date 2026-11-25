"""Anthropic provider seam."""

from .base import TranslationProvider


class AnthropicProvider(TranslationProvider):
    provider_name = "anthropic"

    def translate(self, batch, context="", glossary=""):
        raise NotImplementedError("Use the configured HTTP transport during migration")
