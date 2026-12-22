"""Plain-text helpers shared by the exports (PDF, PowerPoint, Excel): numbers, names and notes
written the same way as in the interface (frontend/src/components/format.js)."""

import re

from app.models.agent_outputs import JsonScalar, Metric

from .content import ReportContent


def scalar(value: JsonScalar) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return number(value)
    return str(value)


def number(value: float) -> str:
    """Like formatNumber() in the interface: thousands separators, at most 2 decimals."""
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def format_metric(metric: Metric, with_unit: bool = False) -> str:
    text = scalar(metric.value)
    if metric.unit == "%":
        return f"{text}%"
    if with_unit and metric.unit:
        return f"{text} {metric.unit}"
    return text


def humanize(name: str) -> str:
    """ "q1_late_delivery_pct_max" -> "Late delivery pct max" (as humanize() in the interface)."""
    text = re.sub(r"^q\d+_", "", name).replace("_", " ")
    return text[:1].upper() + text[1:]


def duration(ms: int) -> str:
    if ms < 1000:
        return f"{ms} ms"
    seconds = max(0, round(ms / 1000))
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60} s"


def paragraphs(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n\n") if p.strip()]


def evidence_text(names: list[str], content: ReportContent) -> str:
    """Metric names -> their plain descriptions ("Late delivery share, Nov 2017") where we have them."""
    by_name = {m.name.lower(): m for m in content.analysis.metrics} if content.analysis else {}
    labels = []
    for name in names:
        metric = by_name.get(name.strip().lower())
        labels.append(metric.description or humanize(metric.name) if metric else name)
    return "; ".join(labels)


def quality_notes(content: ReportContent) -> list[str]:
    """The Data Quality Agent's problems as sentences (or that every check passed)."""
    if content.quality is None:
        return []
    notes = []
    for check in content.quality.problems:
        if check.status == "info":
            continue
        note = f"{check.status.capitalize()}: {check.detail}"
        notes.append(note if not check.recommendation else f"{note} {check.recommendation}")
    if not notes and content.quality.checks:
        notes.append(f"All {len(content.quality.checks)} data quality checks passed.")
    return notes


def meta(content: ReportContent) -> list[str]:
    parts = [content.dataset_name, f"{content.created_at:%d %b %Y}"]
    if content.status.value != "completed":
        parts.append(f"Status: {content.status.value.replace('_', ' ')}")
    return parts
