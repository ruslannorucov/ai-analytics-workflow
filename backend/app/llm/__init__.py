"""LLM layer: the only place that talks to a language model.

Agents ask for a validated Pydantic object (structured output) and never see the
provider. The layer adds what every call needs: a token budget checked before
each call, token accounting per agent, and one retry when the answer does not
fit the schema.

    llm = LlmClient(create_chat_model(settings, model), TokenBudget(...), model_name=model)
    plan = llm.structured(NodeId.ORCHESTRATOR, AnalysisPlan, system="...", user="...")
"""

from .budget import TokenBudget, TokenUsage
from .client import LlmCall, LlmClient, StructuredLlm
from .errors import BudgetExceededError, LlmCallError, LlmError, LlmOutputError
from .factory import SUPPORTED_PROVIDERS, create_chat_model
from .pricing import ModelPrice, price_table

__all__ = [
    "SUPPORTED_PROVIDERS",
    "BudgetExceededError",
    "LlmCall",
    "LlmCallError",
    "LlmClient",
    "LlmError",
    "LlmOutputError",
    "ModelPrice",
    "StructuredLlm",
    "TokenBudget",
    "TokenUsage",
    "create_chat_model",
    "price_table",
]
