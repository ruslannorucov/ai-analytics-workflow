"""Budget guard: token accounting and limits for one run.

Two limits from the settings:
- LLM_MAX_TOKENS_PER_RUN: the most tokens one run may use.
- LLM_DAILY_TOKEN_LIMIT: the most tokens all runs of a day may use. The tokens
  already used today come from the run history when the run starts.

check() runs before every call and stops the run once a limit is reached. A call
can still overshoot by at most LLM_MAX_OUTPUT_TOKENS plus its prompt, because the
size of an answer is known only afterwards. Thinking tokens are part of the
output tokens, so they count too.
"""

from dataclasses import dataclass

from app.cancellation import CancelToken

from .errors import BudgetExceededError


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0  # includes thinking (reasoning) tokens

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)

    @classmethod
    def from_metadata(cls, metadata: dict | None) -> "TokenUsage":
        """Read LangChain's usage_metadata (same keys for every provider)."""
        metadata = metadata or {}
        return cls(int(metadata.get("input_tokens") or 0), int(metadata.get("output_tokens") or 0))


class TokenBudget:
    def __init__(self, *, max_tokens_per_run: int, daily_token_limit: int, used_today: int = 0,
                 cancel: CancelToken | None = None):
        if max_tokens_per_run < 1 or daily_token_limit < 1:
            raise ValueError("token limits must be positive")
        self.max_tokens_per_run = max_tokens_per_run
        self.daily_token_limit = daily_token_limit
        self.used_today_before_run = max(0, used_today)
        self._cancel = cancel  # of the run: a stopped run makes no more calls either
        self._by_node: dict[str, TokenUsage] = {}

    @property
    def run_usage(self) -> TokenUsage:
        total = TokenUsage()
        for usage in self._by_node.values():
            total += usage
        return total

    @property
    def remaining(self) -> int:
        """Tokens left before a limit stops the run (never negative)."""
        used = self.run_usage.total_tokens
        left_in_run = self.max_tokens_per_run - used
        left_today = self.daily_token_limit - self.used_today_before_run - used
        return max(0, min(left_in_run, left_today))

    def check(self) -> None:
        """Raise BudgetExceededError when no tokens are left for another call,
        RunCancelledError when the run was stopped."""
        if self._cancel is not None:
            self._cancel.check()
        used = self.run_usage.total_tokens
        if used >= self.max_tokens_per_run:
            raise BudgetExceededError(
                f"Token budget of this run is used up ({used:,} of {self.max_tokens_per_run:,} tokens)."
            )
        if self.used_today_before_run + used >= self.daily_token_limit:
            raise BudgetExceededError(f"Daily token limit of {self.daily_token_limit:,} tokens is reached.")

    def record(self, node: str, usage: TokenUsage) -> None:
        self._by_node[node] = self._by_node.get(node, TokenUsage()) + usage

    def usage_for(self, node: str) -> TokenUsage:
        return self._by_node.get(node, TokenUsage())
