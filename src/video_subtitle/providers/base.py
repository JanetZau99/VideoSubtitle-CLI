"""Provider contract used by translation orchestration."""

from abc import ABC, abstractmethod
from typing import List, Mapping, Optional


class TranslationProvider(ABC):
    """Provider-independent translation interface."""

    def __init__(self, model: str, temperature: float = 0.1) -> None:
        self.model = model
        self.temperature = temperature

    @abstractmethod
    def translate(
        self,
        batch: List[Mapping[str, str]],
        context: str = "",
        glossary: str = "",
    ) -> List[str]:
        raise NotImplementedError
