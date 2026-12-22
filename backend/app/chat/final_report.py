"""Report Agent: one final report over every result of an analysis (M1 PR 7d).

An analysis grows by calculations from its chat: run 1 answers the brief, runs 2, 3,
... answer follow-up questions, each with its own report (a result tab). When the
user asks for it ("combine everything", the Combine results button), the Report Agent
reads all of them and writes what no single report has: the overall answer to the
brief, the takeaways across results, and what to do. One structured LLM call, like
the chat; our code checks its numbers against the stored results.

The final report is laid out like a single report (BLUF, answer first):

    headline and summary      the Report Agent: the overall answer
    key takeaways             the Report Agent: each names the results it rests on
    recommendations           the Report Agent
    one section per result    each result's own report as it is now (with chart edits)
    shared appendix           approach, calculations, data quality and SQL of each result

Only the Report Agent's text is stored (app.final_reports); the sections are read
from the run history when it is shown, so they always match the result tabs.
"""

from pydantic import BaseModel, Field

from app.agents.number_check import check_text
from app.history import Analysis
from app.llm import StructuredLlm

from .context import Calculation, context_text, evidence

NODE = "report_agent"  # name of its LLM calls in the logs and the token accounting
MIN_RESULTS = 2  # one result is already its own report


class Takeaway(BaseModel):
    statement: str = Field(min_length=1, max_length=400, description="One conclusion across the results.")
    calculations: list[int] = Field(
        min_length=1, description="The numbers of the calculations this takeaway rests on (e.g. [1, 3])."
    )


class FinalReportText(BaseModel):
    """What the Report Agent writes; the sections below it are the results' own reports."""

    headline: str = Field(
        min_length=1, max_length=160,
        description="The overall answer to the brief in one sentence, with its key number when there is one.",
    )
    summary: str = Field(
        min_length=1, max_length=2000,
        description="The overall answer in one to three short paragraphs (blank line between), answer first.",
    )
    takeaways: list[Takeaway] = Field(
        min_length=1, max_length=5, description="The main conclusions across the results, most important first."
    )
    recommendations: list[str] = Field(
        default_factory=list, max_length=5, description="What the business should do, each one sentence."
    )
    next_questions: list[str] = Field(
        default_factory=list, max_length=3, description="Questions worth asking next, each one sentence."
    )


SYSTEM_PROMPT = """You are the senior analyst who ran every calculation of the analysis below. Write the
final report that brings them together for the stakeholder who ordered it.

The report starts with your text, then shows each calculation's own report as a
section, then an appendix with the methods. So do not retell each section: say what
they mean together.

- headline: the overall answer to the brief in one sentence.
- summary: answer first (the pyramid principle): the overall answer, then how the
  results support it and how they relate (one explains, narrows or contradicts
  another). One to three short paragraphs.
- takeaways: up to five conclusions across the results, most important first; each
  lists the numbers of the calculations it rests on.
- recommendations: concrete actions that follow from the results; none if nothing does.
- next_questions: what is still open, at most three.

Numbers: use only numbers that appear in the results below (metrics, query rows, the
reports). Never calculate a new number: no sums, averages, shares or differences that
are not listed. Keep proven findings and possible causes apart: a possible cause is
written as one ("may", "could"). Say when a result needs care (data quality problems,
row limits). Round numbers the way people read them.

Write plain text, no Markdown. Write in the language of the analysis brief. Keep
metric, view and column names exactly as they are.
"""


def _with_report(calculations: list[Calculation]) -> list[Calculation]:
    return [c for c in calculations if c.report is not None and c.result is not None]


def results(calculations: list[Calculation]) -> list[Calculation]:
    """What a final report combines: the calculations with a report, in order.

    A question that was run again counts once, with its newest result.
    """
    newest = {c.run.question: c.run.id for c in _with_report(calculations)}
    return [c for c in _with_report(calculations) if newest[c.run.question] == c.run.id]


def write_final_report(llm: StructuredLlm, analysis: Analysis, calculations: list[Calculation],
                       dataset_name: str, data_notes: list[str] | None = None) -> dict:
    """The Report Agent's text with the number check of the summary and each takeaway (stored as content)."""
    context = context_text(analysis, calculations, dataset_name, data_notes)
    text = llm.structured(NODE, FinalReportText, system=SYSTEM_PROMPT, user=f"# The analysis\n{context}")
    known = {c.run.seq for c in calculations}
    for takeaway in text.takeaways:  # numbers of calculations that are not in this report are dropped
        takeaway.calculations = [n for n in dict.fromkeys(takeaway.calculations) if n in known]
    metrics, queries = evidence(calculations)
    ignore = analysis.brief

    def check(statement: str) -> dict:
        return check_text(statement, metrics, queries, ignore_text=ignore).model_dump(exclude={"finding"})

    return text.model_dump() | {
        "number_check": {
            "headline": check(text.headline),
            "summary": check(text.summary),
            "takeaways": [check(t.statement) for t in text.takeaways],
        }
    }


def sections_of(calculations: list[Calculation], run_ids: list) -> tuple[list[Calculation], list[Calculation]]:
    """(the results of the final report as they are now, in its order; newer results it does not have yet)."""
    by_id = {c.run.id: c for c in _with_report(calculations)}
    return [by_id[i] for i in run_ids if i in by_id], [c for c in results(calculations) if c.run.id not in run_ids]


def result_label(run, messages) -> str:
    """A result's name, as on its tab: the chat's short title for a calculation, else its question."""
    for message in messages:
        if message.kind == "calculation" and message.run_id == run.id and (message.details or {}).get("title"):
            return message.details["title"]
    return run.question


def build_final_content(repository, analysis: Analysis, final, dataset_name: str):
    """The final report as its exports need it: the stored text and each result's report as it is now."""
    from app.reports.content import (
        FinalReportContent,
        FinalSection,
        ReportNotAvailableError,
        build_report_content,
    )

    runs = {run.id: run for run in repository.list_analysis_runs(analysis.id)}
    messages = repository.list_messages(analysis.id)
    sections = []
    for run_id in final.run_ids:
        run = runs.get(run_id)
        if run is None:  # removed since
            continue
        try:
            content = build_report_content(run, repository.list_steps(run.id), dataset_name,
                                           repository.latest_report_edit(run.id))
        except ReportNotAvailableError:
            continue
        sections.append(FinalSection(seq=run.seq, label=result_label(run, messages), content=content))
    text = final.content
    checks = text.get("number_check", {})
    unmatched = [n for c in [checks.get("headline"), checks.get("summary"), *checks.get("takeaways", [])] if c
                 for n in c.get("unmatched", [])]
    return FinalReportContent(
        analysis_id=analysis.id, brief=analysis.brief, dataset_name=dataset_name, version=final.version,
        created_at=final.created_at, model=final.model, headline=text["headline"], summary=text["summary"],
        takeaways=[(t["statement"], list(t.get("calculations", []))) for t in text.get("takeaways", [])],
        recommendations=list(text.get("recommendations", [])), next_questions=list(text.get("next_questions", [])),
        unmatched=list(dict.fromkeys(unmatched)), sections=sections,
    )
