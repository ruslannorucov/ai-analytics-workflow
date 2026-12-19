"""Errors of the LLM layer. Messages are safe to show in the UI (no keys, no prompts)."""


class LlmError(Exception):
    """Base class for every LLM layer error."""


class LlmConfigError(LlmError):
    """The provider is not supported or its API key is missing."""


class BudgetExceededError(LlmError):
    """The run or the day has used its token budget; no more LLM calls are made."""


class LlmCallError(LlmError):
    """The provider call failed (network, quota, timeout, server error)."""


class LlmOutputError(LlmError):
    """The model's answer did not match the requested schema, even after a retry."""
