"""The analysis chat (M1): the Analyst Chat Agent answers questions about one analysis.

    POST /analyses/{id}/messages -> AnalystChat.reply()
        context.py  what the agent knows: the brief and every finished calculation
        agent.py    one structured LLM call: answer, clarify, calculate or suggest a new analysis
        service.py  checks the numbers, starts a calculation run
        base.py     records the messages, editing, trying again (shared with the dashboard chat)

The agent never computes a number: it quotes the stored results, or it starts a
calculation, a new run of the same analysis (trigger "chat") whose SQL the user
approves like any other.
"""

from .agent import ChatDecision
from .base import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from .service import AnalysisBusyError, AnalystChat, NotEnoughResultsError

__all__ = [
    "AnalysisBusyError",
    "AnalystChat",
    "ChatDecision",
    "EditNotPossibleError",
    "NotEnoughResultsError",
    "OfferNotOpenError",
    "RetryNotPossibleError",
]
