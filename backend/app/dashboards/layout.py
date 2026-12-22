"""Where the cards of a dashboard go. People do not drag cards: this rule places them.

    key numbers     a row of tiles at the top
    time series     a full row each: a line needs the width
    other charts    side by side, two in a row; one that would stand alone takes the full row

Within each group the cards keep the order in which they were added. The Dashboard Agent, when it
built the dashboard from a brief, wishes a place and a width for its cards: those charts come first,
in its order; the others follow by the rule. The grid stays the job of this code: the page has two
columns, so with these sizes no card can overlap another and no row has a hole.
"""

from collections.abc import Sequence
from typing import NamedTuple

from .models import CardContent, CardSize
from .plan import ChartWidth


class Wish(NamedTuple):
    """What the Dashboard Agent wants for a card. None: the rule decides."""

    place: int | None = None
    width: ChartWidth | None = None


def arrange(contents: Sequence[CardContent], wishes: Sequence[Wish] = ()) -> list[tuple[int, CardSize]]:
    """The cards in page order, as (index in `contents`, size)."""
    wishes = list(wishes) or [Wish()] * len(contents)
    lines = {i for i, c in enumerate(contents) if c.chart is not None and c.chart.type == "line"}

    def order(i: int) -> tuple:
        place = wishes[i].place
        return (0, place, i) if place is not None else (1, i not in lines, i)

    numbers = sorted((i for i, c in enumerate(contents) if c.metric is not None),
                     key=lambda i: (wishes[i].place is None, wishes[i].place or 0, i))
    charts = sorted((i for i, c in enumerate(contents) if c.chart is not None), key=order)
    sizes: dict[int, CardSize] = {i: wishes[i].width or ("wide" if i in lines else "half") for i in charts}
    waiting = None  # a half chart with nothing beside it yet
    for i in charts:
        if sizes[i] == "half":
            waiting = i if waiting is None else None
        elif waiting is not None:
            sizes[waiting], waiting = "wide", None
    if waiting is not None:
        sizes[waiting] = "wide"
    return [(i, "number") for i in numbers] + [(i, sizes[i]) for i in charts]
