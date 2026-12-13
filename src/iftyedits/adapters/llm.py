"""Optional LLM provider interface. No provider is required for any pipeline stage."""

from __future__ import annotations

from typing import Protocol

from iftyedits.core.errors import ProviderUnavailableError


class LLMProvider(Protocol):
    """Anything that can complete a prompt and report whether it is usable."""

    name: str

    def available(self) -> bool:
        """Whether credentials/runtime for this provider are present."""
        ...

    def complete(self, prompt: str) -> str:
        """Return the model's text reply, or raise ProviderUnavailableError."""
        ...


class UnavailableProvider:
    """Default provider used when no credentials are configured."""

    name = "none"

    def __init__(self, reason: str = "No LLM provider configured") -> None:
        self.reason = reason

    def available(self) -> bool:
        """Always False."""
        return False

    def complete(self, prompt: str) -> str:
        """Always raises, stating why the feature is unavailable."""
        raise ProviderUnavailableError(self.reason)
