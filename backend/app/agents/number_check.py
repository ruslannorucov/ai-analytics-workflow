"""Check the numbers in verified findings against the evidence they cite.

The Insight Agent (an LLM) writes findings such as
    "The late delivery rate rose from 6.1% to 9.4% (+54%)."  evidence: [q1_late_rate_pct_latest, ...]
The metric names are already checked (insight.py). This module checks the
numbers, so a model that misreads or invents a number cannot call it "verified".
Each number of a verified finding ends up in one of three lists:

- checked: it is in the finding's own evidence. It equals, after rounding to the
  precision it is written with, a value of a cited metric or a value in the rows
  of a cited query (or its row count); or that value x 100 (a 0.094 share written
  as 9.4%); or the difference or the percent change of two such values ("+3.3
  points", "+54%").
- found_elsewhere: not in the cited evidence, but a value of another metric or
  query row of the same analysis. The number is real; the citation is just
  incomplete (e.g. an item count from the same row as the cited sales total).
- unmatched: nowhere in the analysis. This is what makes a run needs_review.

Signs are ignored ("fell by 5%" against a change of -5.0).

Not checked, to avoid false alarms: dates and years (2018-08, 31 May, 2017), small whole
numbers up to 12 ("3 months", "top 5 states"), numbers glued to letters (q1,
3rd) and numbers that already appear in the user's question.

Number formats vary with the language of the answer: 12,345 / 12.345 / 12 345
(thousands), 8.3 / 8,3 (decimals), and words such as "1.2 million" or "96 min"
(Azerbaijani for thousand). An ambiguous token matches if any reading matches.
"""

import math
import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from itertools import combinations

from pydantic import BaseModel

from app.models.agent_outputs import FindingCheck, JsonScalar, Metric, QueryOutput, VerifiedFinding

SMALL_WHOLE_NUMBER = 12
MAX_DERIVED_VALUES = 120  # pairwise differences grow fast; enough for a few metrics and rows

_DATES = re.compile(r"\b(?:1[89]|20)\d\d-\d{1,2}(?:-\d{1,2})?\b|\b\d{1,2}[./]\d{1,2}[./](?:1[89]|20)?\d\d\b")
_MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December|"
           "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec|"
           "[Yy]anvar|[Ff]evral|[Mm]art|[Aa]prel|[İi]yun|[İi]yul|[Aa]vqust|[Ss]entyabr|[Oo]ktyabr|[Nn]oyabr|[Dd]ekabr")
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
#: A day next to a month name. "In May 31 loans were late" is a count, not a day: after the month a
#: day needs a year, a word such as "on" before the month, or the end of the clause after it.
_DAYS_OF_MONTHS = re.compile(
    rf"\b{_DAY}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:(?:{_MONTHS})|may(?=\s+(?:19|20)\d\d))"
    rf"|\b(?:{_MONTHS})\.?\s+{_DAY}(?:,?\s+(?:19|20)\d\d\b|(?=\s*(?:[;:)]|[.,](?!\d)|$)))"
    rf"|\b(?:[Oo]n|[Bb]y|[Uu]ntil|[Ss]ince|[Ff]rom|to|[Bb]efore|[Aa]fter|[Bb]etween)\s+(?:{_MONTHS})\s+{_DAY}\b(?![.,]?\d|\s?%)")
_NUMBER = re.compile(
    r"(?<![\w.,])[-+−]?\d{1,3}(?:(?:[,.]|\s(?=\d{3}\b))\d{3})+(?:[.,]\d+)?(?!\w)"  # 12,345 / 1.234,5 / 12 345
    r"|(?<![\w.,])[-+−]?\d+(?:[.,]\d+)?(?=\s?(?:k|K|m|M|bn)\b)"  # 96k, 1.2M
    r"|(?<![\w.,])[-+−]?\d+(?:[.,]\d+)?(?![\w]|[.,]\d)"  # 8.3 / 8,3 / 120
)
_MULTIPLIERS = {
    "k": 1e3, "thousand": 1e3, "min": 1e3, "mil": 1e3,
    "m": 1e6, "million": 1e6, "millions": 1e6, "mln": 1e6, "milyon": 1e6, "milhão": 1e6, "milhões": 1e6,
    "bn": 1e9, "billion": 1e9, "milyard": 1e9, "bilhão": 1e9, "bilhões": 1e9,
}
_MULTIPLIER_AFTER = re.compile(r"\s?([A-Za-zçğıöşüÇĞİÖŞÜãõ]+)")


class NumberInText(BaseModel):
    """One number as written, with the values it can mean."""

    text: str
    readings: list[float]  # candidate values (an ambiguous separator gives two)
    decimals: list[int]  # precision of each reading, as written
    scales: list[float] = [1.0]  # also 1e3 for "96k" or "96 min", 1e6 for "1.2 million"


def numbers_in(text: str, ignore: Iterable[str] = ()) -> list[NumberInText]:
    """The numbers worth checking in `text` (see the module docstring for what is skipped)."""
    ignored = {_normalise(token) for token in ignore}
    text = _DAYS_OF_MONTHS.sub(" ", _DATES.sub(" ", text))
    found = []
    for match in _NUMBER.finditer(text):
        token = match.group().strip()
        unsigned = token.lstrip("+-−")
        number = _parse(unsigned)
        if number is None or _normalise(unsigned) in ignored:
            continue
        readings, decimals = number
        scale = _scale_after(text, match.end())
        whole = all(d == 0 for d in decimals)
        percent = text[match.end():match.end() + 2].strip().startswith("%")
        if scale is None and whole and not percent:
            if all(abs(value) <= SMALL_WHOLE_NUMBER for value in readings):
                continue
            if all(1900 <= value <= 2100 for value in readings):  # a year
                continue
        # "min" or "m" can also be minutes or metres: the plain reading stays possible.
        scales = [1.0] if scale is None else [1.0, scale]
        found.append(NumberInText(text=token, readings=readings, decimals=decimals, scales=scales))
    return found


def evidence_values(
    evidence: Iterable[str], metrics: list[Metric], queries: list[QueryOutput]
) -> list[float]:
    """The numbers a finding may use: its cited metrics and the rows of its cited queries."""
    by_metric = {m.name.lower(): m for m in metrics}
    by_query = {q.purpose.lower(): q for q in queries}
    values: list[float] = []
    for item in evidence:
        key = item.strip().lower()
        if key in by_metric:
            values += _numeric([by_metric[key].value])
        elif key in by_query:
            query = by_query[key]
            values += _numeric([query.row_count])
            values += _numeric(value for row in query.sample_rows for value in row.values())
    return list(dict.fromkeys(values))  # unique, in order


def check_findings(
    findings: list[VerifiedFinding],
    metrics: list[Metric],
    queries: list[QueryOutput],
    question: str = "",
) -> list[FindingCheck]:
    """One FindingCheck per verified finding."""
    in_question = [n.text.lstrip("+-−") for n in numbers_in(question)]
    everything = evidence_values([m.name for m in metrics] + [q.purpose for q in queries], metrics, queries)
    anywhere = everything + [v * 100 for v in everything]  # no pairs: too many values to combine
    checks = []
    for index, finding in enumerate(findings):
        cited = _with_derived(evidence_values(finding.evidence, metrics, queries))
        check = FindingCheck(finding=index)
        for number in numbers_in(finding.statement, ignore=in_question):
            if _matches(number, cited):
                check.checked.append(number.text)
            elif _matches(number, anywhere):
                check.found_elsewhere.append(number.text)
            else:
                check.unmatched.append(number.text)
        checks.append(check)
    return checks


# -- helpers -----------------------------------------------------------------------------


def _parse(token: str) -> tuple[list[float], list[int]] | None:
    """All readings of a number token, with the decimals each one is written with."""
    token = token.replace("\u00a0", " ").replace(" ", "")
    readings: list[tuple[str, int]] = []
    if "," in token and "." in token:  # both: the last one is the decimal separator
        decimal_sep = "," if token.rfind(",") > token.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        plain = token.replace(thousands, "").replace(decimal_sep, ".")
        readings.append((plain, len(plain.split(".")[1])))
    elif "," in token or "." in token:
        sep = "," if "," in token else "."
        parts = token.split(sep)
        if len(parts) > 2:  # 1,234,567: only thousands
            readings.append(("".join(parts), 0))
        else:
            readings.append((f"{parts[0]}.{parts[1]}", len(parts[1])))  # decimal
            if len(parts[1]) == 3:  # 12,345 or 12.345: maybe thousands
                readings.append(("".join(parts), 0))
    else:
        readings.append((token, 0))
    values, decimals = [], []
    for text, places in readings:
        try:
            values.append(float(Decimal(text)))
        except InvalidOperation:
            return None
        decimals.append(places)
    return values, decimals


def _scale_after(text: str, end: int) -> float | None:
    word = _MULTIPLIER_AFTER.match(text, end)
    return _MULTIPLIERS.get(word.group(1).lower()) if word else None


def _numeric(values: Iterable[JsonScalar]) -> list[float]:
    out = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value):
            out.append(float(value))
    return out


def _with_derived(values: list[float]) -> list[float]:
    """Each value, its x100 form, and the differences and percent changes of pairs."""
    allowed = list(values)
    allowed += [v * 100 for v in values]
    base = values[:MAX_DERIVED_VALUES]
    for a, b in combinations(base, 2):
        allowed.append(b - a)
        if a:
            allowed.append((b - a) / a * 100)
        if b:
            allowed.append((a - b) / b * 100)
    return allowed


def _matches(number: NumberInText, allowed: list[float]) -> bool:
    for reading, places in zip(number.readings, number.decimals):
        for scale in number.scales:
            if any(_rounds_to(abs(value) / scale, reading, places) for value in allowed):
                return True
    return False


def _rounds_to(value: float, written: float, places: int) -> bool:
    """True when `value` written with `places` decimals gives `written`.

    Whole numbers with trailing zeros may be rounded further: "96,000" matches 96,478.
    A tiny tolerance absorbs float noise (8.25 -> 8.3 with half-up rounding as well).
    """
    if places == 0 and written >= 1000:
        zeros = len(str(int(written))) - len(str(int(written)).rstrip("0"))
        step = 10 ** zeros
    else:
        step = 10 ** -places
    return abs(value - written) <= step / 2 + 1e-9 * max(1.0, abs(value))


def _normalise(token: str) -> str:
    return token.replace(",", ".").replace(" ", "")


def check_text(
    text: str, metrics: list[Metric], queries: list[QueryOutput], cited: Iterable[str] = (), ignore_text: str = ""
) -> FindingCheck:
    """The numbers of any answer (e.g. a chat reply), checked like a verified finding.

    cited: the metric names or query purposes the answer says it uses; with none,
    every metric and query of the analysis counts as cited. ignore_text: numbers
    written there (the user's message, the brief) are not checked.
    """
    evidence = list(cited) or [m.name for m in metrics] + [q.purpose for q in queries] or ["none"]
    finding = VerifiedFinding(statement=text, evidence=evidence)
    return check_findings([finding], metrics, queries, question=ignore_text)[0]
