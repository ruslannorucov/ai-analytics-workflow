"""Where the cards of a dashboard go. People do not drag cards: this rule places them.

    key numbers     a row of tiles at the top
    time series     a full row each: a line needs the width
    other charts    side by side, two in a row; the last one takes the full row when it is alone

Within each group the cards keep the order in which they were added. The page is a grid with
two columns, so with these sizes no card can overlap another and no row has a hole.
"""

from .models import CardContent, CardSize


def arrange(contents: list[CardContent]) -> list[tuple[int, CardSize]]:
    """The cards in page order, as (index in `contents`, size)."""
    numbers = [i for i, c in enumerate(contents) if c.metric is not None]
    lines = [i for i, c in enumerate(contents) if c.chart is not None and c.chart.type == "line"]
    others = [i for i, c in enumerate(contents) if c.chart is not None and c.chart.type != "line"]
    alone = others[-1] if len(others) % 2 else None
    return ([(i, "number") for i in numbers] + [(i, "wide") for i in lines]
            + [(i, "wide" if i == alone else "half") for i in others])
