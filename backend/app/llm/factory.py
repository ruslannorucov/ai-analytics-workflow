"""Create a LangChain chat model for the configured provider.

Every provider's LangChain class implements the same BaseChatModel interface
(invoke, with_structured_output, usage_metadata), so the rest of the code does
not change when the provider does. Adding a provider (e.g. Anthropic) means
adding one builder function to SUPPORTED_PROVIDERS and its API key setting.
The provider package is imported only when it is used.
"""

from collections.abc import Callable

from langchain_core.language_models import BaseChatModel

from app.config import Settings

from .budget import TokenBudget
from .client import LlmCall, LlmClient, LlmFallback
from .errors import LlmConfigError


def _google_genai(settings: Settings, model: str, max_retries: int) -> BaseChatModel:
    from langchain_google_genai import ChatGoogleGenerativeAI

    if settings.gemini_api_key is None:
        raise LlmConfigError("GEMINI_API_KEY is not set.")
    return ChatGoogleGenerativeAI(
        model=model,
        api_key=settings.gemini_api_key.get_secret_value(),
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
        thinking_budget=settings.llm_thinking_budget,
        timeout=settings.llm_timeout_seconds,
        max_retries=max_retries,
    )


SUPPORTED_PROVIDERS: dict[str, Callable[[Settings, str, int], BaseChatModel]] = {
    "google_genai": _google_genai,
}


def create_chat_model(settings: Settings, model: str | None = None, max_retries: int | None = None) -> BaseChatModel:
    """A chat model for `model` (default: LLM_MODEL) from LLM_PROVIDER.

    max_retries: the provider SDK's own retries on 429/503 (default LLM_MAX_RETRIES).
    """
    builder = SUPPORTED_PROVIDERS.get(settings.llm_provider)
    if builder is None:
        supported = ", ".join(sorted(SUPPORTED_PROVIDERS))
        raise LlmConfigError(f"LLM provider {settings.llm_provider!r} is not supported. Supported: {supported}.")
    retries = settings.llm_max_retries if max_retries is None else max_retries
    return builder(settings, model or settings.llm_model, retries)


def create_llm_client(
    settings: Settings, model: str, budget: TokenBudget,
    observer: Callable[[LlmCall | LlmFallback], None] | None = None,
) -> LlmClient:
    """An LlmClient for `model`, then its fallbacks (LLM_FALLBACK_MODELS) for when a model is busy.

    Every model but the last retries only LLM_RETRIES_BEFORE_FALLBACK times: moving
    to a free model is faster than waiting for a busy one.
    """
    names = [model, *settings.fallback_models(model)]
    quick = min(settings.llm_retries_before_fallback, settings.llm_max_retries)
    chain = [(name, create_chat_model(settings, name, None if name == names[-1] else quick)) for name in names]
    return LlmClient(chain[0][1], budget, model_name=model, observer=observer, fallbacks=chain[1:])
