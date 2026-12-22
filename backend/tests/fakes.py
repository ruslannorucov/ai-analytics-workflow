"""A fake LLM for workflow tests: canned answers, no network, no cost.

Answers are queued per schema name. An answer can be a Pydantic object, or a
function that receives the prompt (to check what the agent sent) and returns one.
"""

from collections import defaultdict
from collections.abc import Callable

from app.llm import TokenUsage

TOKENS_PER_CALL = TokenUsage(input_tokens=100, output_tokens=20)


class FakeLlm:
    def __init__(self, answers: dict[str, list] | None = None):
        self.answers = defaultdict(list, {name: list(queue) for name, queue in (answers or {}).items()})
        self.calls: list[dict] = []
        self._usage: dict[str, TokenUsage] = {}

    def structured(self, node, schema, *, system, user):
        self.calls.append({"node": str(node), "schema": schema.__name__, "system": system, "user": user})
        queue = self.answers[schema.__name__]
        if not queue:
            raise AssertionError(f"no fake answer left for {schema.__name__}")
        answer = queue.pop(0)
        try:
            answer = answer(user) if isinstance(answer, Callable) else answer
        finally:  # like a provider: the tokens are known when the call returns
            self._usage[node] = self._usage.get(node, TokenUsage()) + TOKENS_PER_CALL
        if isinstance(answer, Exception):
            raise answer
        return schema.model_validate(answer.model_dump() if hasattr(answer, "model_dump") else answer)

    def usage_for(self, node) -> TokenUsage:
        return self._usage.get(node, TokenUsage())

    def calls_for(self, schema_name: str) -> list[dict]:
        return [call for call in self.calls if call["schema"] == schema_name]
