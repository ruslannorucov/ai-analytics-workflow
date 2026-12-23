"""Chart colours: the rules a chart's colours follow, the same in the interface and every export.

A chart's ChartSpec.colors (set in the chat, e.g. "shade the bars from high to low",
"highlight the top 3", "negatives in red", or a single colour in the editor) names
a mode and hues, never raw colours. Every colour comes from the ramps below: seven
steps per hue, light to dark, made in OKLab so the steps look evenly spaced. Each
step clears 2:1 contrast on both the light (#ffffff) and the dark (#161b19) chart
surface, and the middle step (the "single" colour) clears 4:1 on both, so one set
of ramps serves both themes. The rules follow common data-visualisation practice:
magnitude is one hue light to dark (sequential), sign is two hues with a gray
middle (diverging), and a highlight keeps everything else gray. Colour is never the
only cue: bar length and direction carry the same information.

frontend/src/state/chartColors.js has the same ramps and rules; tests on both sides
check the same cases.
"""

import re

from app.models.agent_outputs import ChartColors, ChartSpec, JsonScalar

RAMPS: dict[str, list[str]] = {
    "green": ["#6eb891", "#5ba881", "#489971", "#348961", "#1c7a52", "#006a44", "#035939"],
    "blue": ["#6bacfe", "#549bf4", "#418be4", "#2c7ad5", "#136ac6", "#025bb0", "#024c96"],
    "orange": ["#fb8c59", "#eb7a45", "#da682f", "#ca5613", "#b54800", "#9d3e00", "#863401"],
    "purple": ["#b699ff", "#a885fa", "#9974eb", "#8a63dc", "#7c52cd", "#6e40be", "#612daf"],
    "red": ["#ff8780", "#fa6a65", "#ea5754", "#d94343", "#c92c32", "#b8081f", "#9f0219"],
    "teal": ["#54b9b8", "#3ca9a8", "#1f9999", "#058888", "#067777", "#066767", "#065756"],
    "gray": ["#a3aca7", "#929b97", "#828c87", "#737c77", "#636d68", "#555e59", "#464f4b"],
}
MID = 3  # the step used as "the" colour of a hue
MUTED = RAMPS["gray"][0]  # what a highlight leaves gray
ZERO = RAMPS["gray"][1]
#: The place in the default palette (green, orange, blue, violet, magenta) that looks most like a hue.
NEAREST_DEFAULT = {"green": 0, "teal": 0, "orange": 1, "red": 1, "blue": 2, "purple": 3}
POINT_MODES = ("by_value", "highlight", "diverging")  # one colour per bar


def hue(name: str) -> str:
    return RAMPS[name][MID]


def check_colors(spec: ChartSpec, rows: list[dict[str, JsonScalar]]) -> str | None:
    """Why the colours cannot be drawn on this chart, or None when they can."""
    colors = spec.colors
    if colors is None:
        return None
    if colors.mode == "series":
        if len(colors.hues) > len(spec.y):
            return f"The chart has {len(spec.y)} value column(s) but {len(colors.hues)} colours were given."
        return None
    if spec.type == "line" or len(spec.y) != 1:
        return "Colours by value, highlights and positive/negative colours need a bar chart with one value column."
    if colors.mode == "highlight":
        if not (colors.highlight or colors.top or colors.bottom):
            return "A highlight needs the categories to colour, or the top or bottom n."
        missing = [h for h in colors.highlight if not any(matches(h, row.get(spec.x)) for row in rows)]
        if missing:
            return f'{", ".join(missing)} is not a value of "{spec.x}" on this chart.'
    return None


def series_colors(spec: ChartSpec, default: list[str]) -> list[str]:
    """The colour of each value column (for line charts and charts without per-bar colours)."""
    colors = spec.colors
    hues = colors.hues if colors is not None and colors.mode == "series" else []
    return [hue(hues[i]) if i < len(hues) else default[i % len(default)] for i in range(len(spec.y))]


def line_colors(spec: ChartSpec, default: list[str]) -> list[str]:
    """Colours for a chart with one line per category, in order: the hue a person chose, then the
    default palette without its colour closest to that hue, so that no two lines look alike."""
    colors = spec.colors
    hues = colors.hues[:1] if colors is not None and colors.mode == "series" else []
    skip = {NEAREST_DEFAULT[h] for h in hues if h in NEAREST_DEFAULT}
    return [hue(h) for h in hues] + [c for i, c in enumerate(default) if i not in skip]


def point_colors(spec: ChartSpec, rows: list[dict[str, JsonScalar]]) -> list[str] | None:
    """One colour per row (bar) for by_value, highlight and diverging; None for the other charts."""
    colors = spec.colors
    if colors is None or colors.mode not in POINT_MODES or check_colors(spec, rows) is not None:
        return None
    values = [_number(row.get(spec.y[0])) for row in rows]
    if colors.mode == "by_value":
        return _by_value(colors, values)
    if colors.mode == "diverging":
        positive = hue(colors.hues[0] if colors.hues else "blue")
        negative = hue(colors.hues[1] if len(colors.hues) > 1 else "red")
        return [MUTED if v is None else positive if v > 0 else negative if v < 0 else ZERO for v in values]
    return _highlight(colors, spec, rows, values)


def _by_value(colors: ChartColors, values: list[float | None]) -> list[str]:
    ramp = RAMPS[colors.hues[0] if colors.hues else "green"]
    known = [v for v in values if v is not None]
    if not known:
        return [MUTED] * len(values)
    low, high = min(known), max(known)
    out = []
    for v in values:
        if v is None:
            out.append(MUTED)
            continue
        t = 1.0 if high == low else (v - low) / (high - low)
        if colors.order == "low_dark":
            t = 1 - t
        out.append(ramp[round(t * (len(ramp) - 1))])
    return out


def _highlight(colors: ChartColors, spec: ChartSpec, rows, values: list[float | None]) -> list[str]:
    color = hue(colors.hues[0] if colors.hues else "green")
    marked = {i for i, row in enumerate(rows) if any(matches(h, row.get(spec.x)) for h in colors.highlight)}
    ranked = sorted((i for i, v in enumerate(values) if v is not None), key=lambda i: values[i])
    if colors.top:
        marked |= set(ranked[::-1][: colors.top])
    if colors.bottom:
        marked |= set(ranked[: colors.bottom])
    return [color if i in marked else MUTED for i in range(len(rows))]


_PERIOD = re.compile(r"^\d{4}-\d{2}")


def matches(wanted: str, value: JsonScalar) -> bool:
    """A category matches without regard to case; a period matches its dates ("2018-03" is "2018-03-01")."""
    have = "" if value is None else str(value).strip().lower()
    want = wanted.strip().lower()
    return have == want or bool(_PERIOD.match(want) and have.startswith(want))


def _number(value: JsonScalar) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
