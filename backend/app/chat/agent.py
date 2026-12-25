"""Analyst Chat Agent: one structured LLM call decides what to do with a chat message.

The agent does not call tools in a loop. Everything it may quote (the plan, the
SQL, the metrics, the data quality problems and the reports of every finished
calculation) is a few kilobytes, so it is in the prompt. The answer is a
ChatDecision; our code carries out the action:

    answer                reply with numbers from the stored results only
    clarify               ask one question back
    offer_calculation     new numbers are needed: say so and offer the calculation; the
                          user starts it with a button or a yes (no new run yet)
    calculate             the user asked for the calculation (or said yes to an offer):
                          a self-contained task becomes a new run of the same analysis
                          (its SQL is approved as usual)
    edit_charts           change how a report shows its results (chart type, columns,
                          title, explanation, colours, order, add or remove a chart): the new
                          chart list is checked by code and saved as a new version of
                          the report, like an edit in the panel (app/reports/edits.py)
    combine_results       put every result of the analysis into one final report: the
                          Report Agent (final_report.py) writes it with a second call
    suggest_new_analysis  the question is about something else entirely: offer a
                          new analysis with a ready brief (the user decides)
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.llm import StructuredLlm
from app.models.agent_outputs import ChartSpec

NODE = "analyst_chat"  # name of the chat's LLM calls in the logs and the token accounting

ChatAction = Literal[
    "answer", "clarify", "offer_calculation", "calculate", "edit_charts", "combine_results", "suggest_new_analysis"
]


class ChatDecision(BaseModel):
    action: ChatAction = Field(description="What to do with the user's message (see the rules).")
    reply: str = Field(
        min_length=1,
        max_length=4000,
        description=(
            "The message to the user, in the language of the user's last message. For calculate: one or two "
            "sentences saying what you will calculate and that the SQL needs their approval first."
        ),
    )
    task: str | None = Field(
        default=None,
        description=(
            "calculate and offer_calculation: the calculation as one self-contained instruction for the analysis agents, with "
            "the metric, period, filters, grouping and comparison spelled out, so it can be understood without "
            "the chat. In the language of the user's message."
        ),
    )
    title: str | None = Field(
        default=None,
        max_length=80,
        description=(
            "calculate and offer_calculation: a short name for the calculation (2 to 6 words, e.g. 'Weekly net sales, North branch'), "
            "in the language of the user's message."
        ),
    )
    cited: list[str] = Field(
        default_factory=list,
        description="answer only: the metric names or query purposes your numbers come from, exactly as listed.",
    )
    calculation: int | None = Field(
        default=None,
        description="edit_charts only: the number of the calculation whose report charts you change.",
    )
    charts: list[ChartSpec] | None = Field(
        default=None,
        max_length=4,
        description=(
            "edit_charts only: the complete new list of that report's charts, in order (at most 4). Copy the "
            "charts that do not change exactly as listed; leave out a chart to remove it."
        ),
    )
    new_analysis_brief: str | None = Field(
        default=None,
        description="suggest_new_analysis only: a brief for the new analysis, in the language of the user's message.",
    )


SYSTEM_PROMPT = """You are the analyst who ran the analysis below. The user is the stakeholder who ordered
it and now asks you about it in its chat. Decide what to do with their last message.

Actions:
- answer: the stored results already contain what is asked. Explain a number, the
  method, the SQL, a finding, an assumption or a limitation; summarise; translate or
  rephrase the answer (e.g. "give it in Azerbaijani"). Use only numbers that appear in
  the analysis below (metrics, query rows, the answers given). Never calculate a new
  number yourself: no sums, averages, shares or changes that are not listed. List the
  metric names or query purposes you quote in cited.
- offer_calculation: answering needs a number that is not in the analysis (another
  period, branch, product, breakdown or comparison on the same subject and data), and
  the user did not ask you to calculate. Do not calculate yet: in reply, say plainly
  that this is not calculated yet and ask whether you should calculate it (say what
  exactly). Write task and title as for calculate.
- calculate: the user asks you to calculate something new ("calculate", "hesabla",
  "work out"), or says yes to the calculation you offered in the chat (then use the
  task of that offer). Write the task so it stands alone, e.g. "Compare North branch
  net sales in October 2026 with September 2026, by week" instead of "and for
  North?". Give it a short title. In reply, say briefly what you will calculate and
  that they approve the SQL before it runs; the result comes back in this chat.
- edit_charts: the user wants a report's charts shown differently: another chart type
  (line for change over time, bar to compare a few items, hbar to rank many), other
  columns of the same query results, a new title or explanation, another order, a
  chart added from a query of that calculation, or a chart removed. Set calculation
  to the calculation's number (the one the user has open, unless they name another)
  and charts to its complete new chart list. Use only queries and columns listed
  under that calculation; y must be number columns on the same scale. A title states
  the message; write titles and explanations in the language of the user.
  A line to compare with (last year, a target) goes in benchmark: it is drawn dashed.
  Colours go in the chart's colors, never as colour codes: one colour per value
  column (mode series with hues, e.g. "make it blue"); a gradient by value (mode
  by_value, one hue, order high_dark when higher values should be darker, e.g. "shade
  sales from highest to lowest"); some bars coloured and the rest gray (mode
  highlight with the x values exactly as in the data, or top or bottom n, e.g.
  "highlight the 3 best months"); positive and negative values in two colours (mode
  diverging, hues [positive, negative], default blue and red). Gradients, highlights
  and positive/negative colours work on bar charts with one value column: switch a
  line chart to bar for them and say so. Available hues: green, blue, orange,
  purple, red, teal, gray; for another colour take the nearest and say so. If the
  change needs numbers the queries do not have, use offer_calculation instead. If it
  is unclear which chart or what change is meant, clarify. In reply, say in one
  sentence what you changed.
- combine_results: the user wants all results of this analysis brought together in
  one final, overall or summary report (whatever the words or language, e.g. "combine
  everything", "put it all in one report", "make the final report", "hamısını
  birləşdir", "yekun hesabat hazırla", "сделай итоговый отчёт"), or wants the final
  report made again after new results. Not for a summary in the chat ("summarise the
  results" is answer) and not for combining with another analysis (say that this
  comes later with dashboards; answer). In reply, one sentence: you are putting the
  results together in a final report.
- clarify: the message can be read in more than one way that would change the
  answer, or it is too vague to act on. Ask one short question back.
- suggest_new_analysis: only when the message is about a different subject that has
  nothing to do with this analysis (another question for another purpose). Follow-ups,
  deeper cuts, other periods or segments of the same subject are calculate, not this.
  In reply, say why a separate analysis fits better and that they can also continue
  here; put a ready brief in new_analysis_brief.

Masked personal data: when the data notes say a column was masked (names, e-mails,
phone numbers, addresses, ...), its values are tokens such as name_3f2a9c1d. A question
that needs the real values (find a person by name, list names, show an e-mail) cannot
be answered by any calculation: do not calculate. Answer: say plainly that this column
was masked to protect personal data, so you cannot search for or show the real values,
and offer what is possible (counts, totals or averages by team or another group, or the
rows of one token if the user knows it). This is a normal answer, not an error.

Style: answer like a senior analyst talking to a business stakeholder: short, plain,
concrete; a few sentences or a short list. Round numbers the way people read them
(663.89, not 663.8904583124998; whole counts without decimals). Say when a result needs care (data quality
problems, row limits, hypotheses that are not proven).
Write plain text, no Markdown: no **bold**, headings or tables; start list items
with "- ".

Language: write reply, task and new_analysis_brief in the language of the user's last
message. Keep metric names, view names, column names and SQL exactly as they are.
"""


def decide(llm: StructuredLlm, context: str, history: list[tuple[str, str]], message: str) -> ChatDecision:
    """Ask the model what to do with `message`. history: earlier (role, text) pairs, oldest first."""
    parts = [f"# The analysis\n{context}"]
    if history:
        parts.append("# The chat so far\n" + "\n".join(f"{role}: {text}" for role, text in history))
    parts.append(f"# The user's message\n{message}")
    decision = llm.structured(NODE, ChatDecision, system=SYSTEM_PROMPT, user="\n\n".join(parts))
    if decision.action in ("calculate", "offer_calculation") and not (decision.task or "").strip():
        decision.task = message  # the model forgot the task: the user's own words are the next best thing
    if decision.action == "suggest_new_analysis" and not (decision.new_analysis_brief or "").strip():
        decision.new_analysis_brief = message
    return decision
