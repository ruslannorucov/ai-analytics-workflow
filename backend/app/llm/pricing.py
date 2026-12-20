"""Cost estimate of a run: tokens x the model's price per million tokens.

Providers bill input (prompt) and output tokens at different prices; thinking
tokens are billed as output. The estimate uses the paid-tier prices even while
the free tier is used, because the monthly cost limit of a customer (later) is
based on what the same runs would cost on a paid plan.

Prices change: DEFAULT_PRICES holds the published prices when this file was
written, and LLM_PRICES in the environment overrides or adds models without a
code change, e.g.
    LLM_PRICES={"gemini-flash-latest": [1.50, 9.00]}
A model with no price gets no estimate (None), never a guessed number.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from .budget import TokenUsage

MILLION = Decimal(1_000_000)
COST_PLACES = Decimal("0.000001")  # app.runs.cost_estimate_usd is numeric(12,6)


@dataclass(frozen=True)
class ModelPrice:
    """USD per 1 million tokens."""

    input_per_million: Decimal
    output_per_million: Decimal

    @classmethod
    def of(cls, input_per_million: float | str, output_per_million: float | str) -> "ModelPrice":
        price = cls(Decimal(str(input_per_million)), Decimal(str(output_per_million)))
        if price.input_per_million < 0 or price.output_per_million < 0:
            raise ValueError("prices cannot be negative")
        return price

    def cost(self, usage: TokenUsage) -> Decimal:
        total = (usage.input_tokens * self.input_per_million + usage.output_tokens * self.output_per_million) / MILLION
        return total.quantize(COST_PLACES, rounding=ROUND_HALF_UP)


# Gemini API paid tier, standard (not batch), text input, prompts up to 200k tokens.
# Source: https://ai.google.dev/gemini-api/docs/pricing (checked 2026-12-20).
# The "-latest" aliases follow Google's newest Flash / Flash-Lite model, so their
# price can change when the alias moves: check the page and set LLM_PRICES then.
DEFAULT_PRICES: dict[str, ModelPrice] = {
    "gemini-flash-latest": ModelPrice.of("1.50", "9.00"),  # as gemini-3.5-flash
    "gemini-flash-lite-latest": ModelPrice.of("0.25", "1.50"),  # as gemini-3.1-flash-lite
    "gemini-3.5-flash": ModelPrice.of("1.50", "9.00"),
    "gemini-3-flash-preview": ModelPrice.of("0.50", "3.00"),
    "gemini-3.1-flash-lite": ModelPrice.of("0.25", "1.50"),
    "gemini-2.5-flash": ModelPrice.of("0.30", "2.50"),
    "gemini-2.5-flash-lite": ModelPrice.of("0.10", "0.40"),
}


def price_table(overrides: dict[str, tuple[float, float]] | None = None) -> dict[str, ModelPrice]:
    """DEFAULT_PRICES with the LLM_PRICES overrides applied."""
    table = dict(DEFAULT_PRICES)
    for model, (input_price, output_price) in (overrides or {}).items():
        table[model] = ModelPrice.of(input_price, output_price)
    return table
