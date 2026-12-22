"""The analysis chat (M1): the Analyst Chat Agent answers questions about one analysis.

    POST /analyses/{id}/messages -> AnalystChat.reply()
        context.py  what the agent knows: the brief and every finished calculation
        agent.py    one structured LLM call: answer, clarify, calculate or suggest a new analysis
        service.py  records the messages, checks the numbers, starts a calculation run

The agent never computes a number: it quotes the stored results, or it starts a
calculation, a new run of the same analysis (trigger "chat") whose SQL the user
approves like any other.
"""

from .agent import ChatDecision
from .service import (
    AnalysisBusyError,
    AnalystChat,
    EditNotPossibleError,
    NotEnoughResultsError,
    OfferNotOpenError,
    RetryNotPossibleError,
)

__all__ = [
    "AnalysisBusyError",
    "AnalystChat",
    "ChatDecision",
    "EditNotPossibleError",
    "NotEnoughResultsError",
    "OfferNotOpenError",
    "RetryNotPossibleError",
]
