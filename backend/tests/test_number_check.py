"""Numbers in verified findings must be in the evidence they cite (no database, no LLM)."""

import pytest

from app.agents.number_check import check_findings, numbers_in
from app.models.agent_outputs import Metric, QueryOutput, VerifiedFinding

METRICS = [
    Metric(name="q1_late_rate_pct_latest", value=9.42, unit="%"),
    Metric(name="q1_late_rate_pct_previous", value=6.08, unit="%"),
    Metric(name="q1_orders_latest", value=96478),
    Metric(name="q2_share_late", value=0.0815),
    Metric(name="q2_change_pct", value=-5.04, unit="%"),
]
QUERY = QueryOutput(
    purpose="Late orders by state", sql="SELECT 1", columns=["customer_state", "orders", "late_rate_pct"],
    row_count=27, hit_row_limit=False, duration_ms=5,
    sample_rows=[{"customer_state": "SP", "orders": 40501, "late_rate_pct": 5.89},
                 {"customer_state": "RJ", "orders": 12350, "late_rate_pct": 13.47}],
)
ALL = [m.name for m in METRICS]


def _check(statement, evidence=ALL, question=""):
    finding = VerifiedFinding(statement=statement, evidence=evidence)
    return check_findings([finding], METRICS, [QUERY], question=question)[0]


@pytest.mark.parametrize("statement", [
    "The late rate rose from 6.1% to 9.4%.",  # rounded metric values
    "The late rate rose from 6.08% to 9.42%, up 3.34 percentage points.",  # difference of two values
    "Late deliveries grew by 55% relative to the month before.",  # percent change of two values
    "Late deliveries fell by 5% from the earlier period.",  # sign ignored: change is -5.04
    "About 8.2% of orders were late.",  # a 0.0815 share written in percent
    "There were about 96,000 orders in the last month.",  # rounded to thousands
    "There were 96.5k orders.", "There were 96 min sifariş.",  # multiplier words
    "Gecikmə 6,1%-dən 9,4%-ə yüksəldi.",  # decimal comma (Azerbaijani)
    "In August 2018 (2018-08) the top 3 states were late.",  # years, dates, small counts are skipped
    "The late rate was 6.1% on July 31, 2018, and 9.4% on 31 August 2018.",  # days of a month
    "It rose from 6.1% on July 31 to 9.4% on August 31.", "31 avqust 2018 tarixində gecikmə 9,4% idi.",
])
def test_numbers_from_the_evidence_pass(statement):
    check = _check(statement)
    assert check.unmatched == [], check


def test_invented_numbers_are_reported():
    check = _check("The late rate rose from 6.1% to 12.7%, affecting 150,000 orders.")
    assert check.checked == ["6.1"] and check.found_elsewhere == []
    assert check.unmatched == ["12.7", "150,000"]


def test_numbers_outside_the_cited_evidence_are_noted_not_failed():
    # 13.47 is in the query rows, but this finding cites only a metric: a real number, an incomplete citation.
    check = _check("RJ was late 13.5% of the time.", evidence=["q1_late_rate_pct_latest"])
    assert check.checked == [] and check.found_elsewhere == ["13.5"] and check.unmatched == []
    check = _check("RJ was late 13.5% of the time.", evidence=["Late orders by state"])
    assert check.checked == ["13.5"] and check.found_elsewhere == []
    # Differences are only combined from the cited evidence.
    assert _check("SP had 28,151 more orders than RJ.", evidence=["q1_orders_latest"]).unmatched == ["28,151"]
    assert _check("SP had 28,151 more orders than RJ.", evidence=["Late orders by state"]).checked == ["28,151"]
    assert _check("27 states and 40,501 orders in SP.", evidence=["late orders by state"]).unmatched == []


def test_numbers_from_the_question_are_not_checked():
    check = _check("Over the last 18 months the late rate reached 9.4%.", question="Analyse the last 18 months")
    assert check.unmatched == [] and check.checked == ["9.4"]


def test_number_formats():
    numbers = {n.text: n.readings for n in numbers_in("12,345 orders, 1.234,5 BRL, 8,3% and R$ 1,234.56")}
    assert numbers == {"12,345": [12.345, 12345.0], "1.234,5": [1234.5], "8,3": [8.3], "1,234.56": [1234.56]}
    assert numbers_in("q1 metric, 3rd place, version 2.1x, 2017, 2018-08-01, 5 states") == []


@pytest.mark.parametrize(("text", "expected"), [
    ("In May 31 loans were late.", ["31"]),  # a count that happens to follow a month
    ("Of these, 31 may be late.", ["31"]),
    ("In August 25% of the orders were late.", ["25"]),
    ("On August 25.5% were late.", ["25.5"]),
    ("The rate reached 13.5% on May 31, 2018.", ["13.5"]),
    ("The peak was on May 31.", []),
    ("Between June 30 and July 31, 2018 nothing changed.", []),
])
def test_a_day_of_a_month_is_not_a_number_to_check(text, expected):
    assert [number.text for number in numbers_in(text)] == expected
