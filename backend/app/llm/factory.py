"""Create a chat model for the configured provider.

LlmClient needs one method of a model, with_structured_output, which every LangChain
class has, so the rest of the code does not change when the provider does:

    google_genai   Google Gemini
    openai_format  any server that speaks the OpenAI format, e.g. a company's own model

Adding a provider (e.g. Anthropic) means adding one builder function to
SUPPORTED_PROVIDERS and its settings. Its package is imported only when it is used.
"""

from collections.abc import Callable

from app.config import Settings

from .budget import TokenBudget
from .client import ChatModel, LlmCall, LlmClient, LlmFallback
from .errors import LlmConfigError


def _google_genai(settings: Settings, model: str, max_retries: int) -> ChatModel:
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


def _openai_format(settings: Settings, model: str, max_retries: int) -> ChatModel:
    from .openai_format import OpenAiFormatModel

    if settings.llm_base_url is None:
        raise LlmConfigError("LLM_BASE_URL is not set.")
    return OpenAiFormatModel(
        settings.llm_base_url,
        model,
        api_key=settings.llm_api_key.get_secret_value() if settings.llm_api_key else None,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
        answer_format=settings.llm_answer_format,
        extra_body=settings.llm_extra_body,
        timeout=settings.llm_timeout_seconds,
        max_retries=max_retries,
        ca_file=settings.llm_ca_file,
    )


SUPPORTED_PROVIDERS: dict[str, Callable[[Settings, str, int], ChatModel]] = {
    "google_genai": _google_genai,
    "openai_format": _openai_format,
}


def create_chat_model(settings: Settings, model: str | None = None, max_retries: int | None = None) -> ChatModel:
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
