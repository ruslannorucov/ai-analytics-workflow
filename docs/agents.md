# AI agents (Phase 4)

Four agents answer a question together. LangGraph runs them as a graph, keeps the
run's state between steps, and pauses the run while a human approves the SQL.

```
question
   |
   v
Orchestrator Agent -------> SQL & Data Analysis Agent ----------> Data Quality Agent ---------> Insight Agent ---> answer
 AnalysisPlan + route        write_sql -> review_sql -> run_sql    QualityReport                 InsightReport
 + cannot_do                    ^   (interrupt:     |              (code only, no LLM)
                                |    human approval)|
                                +-- guard error / rejection with feedback / database error
```

M1: the plan decides the route. Code (`route_for` in `orchestrator.py`) turns the
agents named in the plan's steps into the order the run follows: the data agents
first, the Data Quality Agent whenever data was read, the Insight Agent last. The
graph has one conditional edge per node (`next_edge` in `graph.py`); agents the
route leaves out, and agents a run never reached, are recorded as `skipped`
(a step with that status and a `node_skipped` event). No LLM call decides a step.
New agents (dashboards, reports) join the route the same way.

M1 PR 6: a run about an uploaded file starts at the **Excel Agent** (the graph has
two start nodes: `excel` for files, `orchestrator` for databases). A database run
records the Excel Agent as skipped. See [Excel Agent](#excel-agent-m1-pr-6).

## Code map

| Path | What it is |
|---|---|
| `app/workflow/definition.py` | The graph structure (nodes, edges), shared with `GET /workflow` |
| `app/workflow/graph.py` | Builds the LangGraph graph from the definition; wraps every agent with recording and error handling |
| `app/workflow/runner.py` | `WorkflowRunner`: `submit`, `start`, `resume` a run; maps the end state to a run status |
| `app/workflow/recorder.py` | `RunRecorder`: writes steps, statuses and events to the run history |
| `app/workflow/events.py` | Event types (`run_started`, `node_started`, `awaiting_approval`, ...) |
| `app/agents/state.py` | `WorkflowState` (shared memory of a run) and the SQL approval models |
| `app/agents/excel.py` | Excel Agent: profile of an uploaded file (code only) |
| `app/agents/orchestrator.py` | Orchestrator Agent |
| `app/agents/sql_analysis.py` | SQL & Data Analysis Agent (a subgraph with the approval pause) |
| `app/agents/analysis.py` | Pandas metrics computed from query results |
| `app/agents/data_quality.py` | Data Quality Agent: result, dataset and freshness checks (code only) |
| `app/agents/insight.py` | Insight Agent and the evidence check |
| `app/llm/` | Provider-independent LLM layer and the budget guard |
| `app/chat/` | Analyst Chat Agent: the chat of an analysis (M1 PR 5) |
| `app/datasets/` | Dataset templates (business rules, metrics, examples) and one Data Source per dataset. See [datasets.md](datasets.md) |
| `scripts/run_question.py` | Ask a question from the terminal |

## Language of the answer

The interface is English, but the agents answer in the language of the question
(`app/agents/language.py`). Ask in Azerbaijani and the plan, the SQL explanations
in the approval card, the answer, findings and follow-up questions come back in
Azerbaijani. View names, column names, SQL and metric names stay in English.

## How a run works

1. `WorkflowRunner.submit(question, dataset=...)` records the run (`app.runs`, with its
   dataset) and starts the graph with `thread_id = run id`. The run's context holds
   the dataset's template and its Data Source, so every agent sees only that data.
2. **Orchestrator** reads the approved schema, the template's business context
   (rules, metric definitions, dimensions) and the data period (read from the
   database by code), and returns `OrchestratorDecision`
   (structured output): can the data answer the question, and the `AnalysisPlan`.
   Unanswerable questions end the run as `failed` with the reason. Parts of the
   question the platform cannot do yet (a forecast, an Excel file, an email, data
   it does not have) go into `cannot_do`: the rest is answered, and every such
   part is stored in the ["I can't do this" log](#i-cant-do-this-log).
   - **Plan approval (M1).** The Orchestrator is a small subgraph:
     `make_plan` (the LLM call) and `review_plan` (`interrupt()`, kind
     `plan_approval`: objective, steps with their agents, views, assumptions,
     `cannot_do`). The reviewer starts the analysis, asks for changes (the
     Orchestrator plans again with the previous plan and the feedback, at most
     `PLAN_MAX_ATTEMPTS` plans) or rejects it (run `rejected`). No SQL is written
     before the plan is approved. Only the first run of an analysis asks
     (`trigger = initial`); chat runs and `PLAN_APPROVAL=false` go straight on.
3. **SQL & Data Analysis** (subgraph):
   - `write_sql`: the LLM proposes 1-4 queries (`SqlProposal`). Each one passes the
     SQL guard (`DataSource.validate_query`) first; guard errors go back to the LLM.
   - `review_sql`: `interrupt()` pauses the run with an approval request (guarded
     SQL, tables, row limit, approach). The run status becomes `awaiting_approval`.
   - Resume with `ApprovalDecision`: approved, rejected with feedback (new SQL), or
     rejected without feedback (run ends as `rejected`).
   - `run_sql`: runs exactly the approved SQL, then `analysis.profile()` computes
     named metrics (`q1_late_rate_pct_latest`, ...) with Pandas, and a Pearson
     correlation only for the column pairs the query names in `correlate`
     (`q1_corr_late_rate_pct_vs_avg_review_score`), from at least 10 rows. A claim
     that two measures are related is verified only with such a metric. See
     [Relationship checks](#relationship-checks).
   - At most `SQL_MAX_ATTEMPTS` SQL generations per run.
4. **Data Quality** checks the data behind the answer. See
   [Data Quality Agent](#data-quality-agent).
5. **Insight** turns the results into an `InsightReport`, with the data quality
   problems and the parts that were not possible in its prompt: it must mention
   them and not draw conclusions a failed check makes unreliable. Every verified finding
   must cite metric names or query purposes that exist; otherwise the run ends as
   `needs_review`.
   - Number check (M0, `app/agents/number_check.py`): every number in a verified
     finding is looked up in the evidence it cites, after rounding to the
     precision it is written with, x100 for shares, or as the difference or
     percent change of two evidence numbers (`checked`). A number from another
     metric or row of the same analysis is noted as `found_elsewhere` (real
     number, incomplete citation). A number found nowhere in the analysis
     (`unmatched`) makes the run `needs_review`. Dates, years, whole numbers up to
     12 and numbers from the question are skipped; decimal commas and
     "k/million/min" words are read. The result is `InsightOutput.finding_checks`,
     shown in the report of the analysis.
   - Charts (M1 PR 7a, `app/agents/charts.py`): the report may choose up to 2
     charts (`ChartSpec`: query, `line`/`bar`/`hbar`, x, up to 3 y columns of the
     same scale, a title that states the message, a one-sentence caption). Our code
     keeps only what can be drawn: the query and columns must exist, y must hold
     numbers, and at least 2 rows must have a value. When none is left, code
     suggests charts from the data (a date column -> line, a label column -> bars,
     horizontal for more than 12; the measure the findings cite first). The result
     is `InsightOutput.charts`. The LLM never writes a value: every point is drawn
     from the query rows, and `QueryOutput.chart_rows` keeps up to 400 rows (4,000
     cells) of a result for that, so a report never queries again.
   - A benchmark in a trend ("each month with the same month a year before") is a
     second column of the same query: the SQL joins the months to themselves by date,
     so a refresh brings a new month together with its benchmark. `ChartSpec.benchmark`
     names that column, and the line is drawn dashed on the screen, in the PDF, in
     PowerPoint and in Excel. In the edit panel it is "Dashed line (benchmark)". Code
     drops it when it is not one of at least two y columns of a line chart.
   - A line chart whose rows have a category beside the date (sales by month and branch)
     gets one line per category. Nothing is stored for it: the rule reads the rows when the
     chart is drawn (`plot()` in `app/reports/charts.py`, `chartSeries()` in
     `frontend/src/state/charts.js`, tests on both sides with the same cases), so the
     screen, the PDF, PowerPoint and Excel agree and older charts follow it too. It draws
     the first value column, for at most 5 categories (the largest); the source line says
     what is left out. A benchmark is dashed in the colour of its category.

Resuming after `interrupt()` runs the interrupted node again from its first line.
That is why the LLM call (`write_sql`, `make_plan`) and the pause (`review_sql`,
`review_plan`) are separate nodes: resuming never calls the LLM again.

## Run statuses

| Run status | When |
|---|---|
| `completed` | Insight Agent finished and every finding has valid evidence |
| `needs_review` | Finished, but evidence is missing, the data hit a row limit, or a data quality check failed |
| `awaiting_approval` | Paused for the plan review or before SQL runs |
| `rejected` | The reviewer rejected the plan or the SQL without feedback |
| `failed` | An agent failed (LLM error, budget, no valid SQL, unanswerable question) |
| `cancelled` | A person stopped it, see [live-events.md](live-events.md#stopping-a-run) |

## Data Quality Agent

Code only: the same data always gives the same checks, and no LLM can talk a
problem away. It follows the usual data quality dimensions (completeness,
uniqueness, validity, consistency, timeliness), like dbt tests or Soda checks.

| Check | Dimension | Status when it finds something |
|---|---|---|
| A query returned no rows | completeness | fail |
| A query was cut at the row limit | completeness | fail |
| Empty values in numeric columns | completeness | warning |
| Negative amounts or counts (`sales`, `qty`, ...; not `change`, `margin`, ...) | validity | warning |
| Duplicate rows, or the same group twice | uniqueness | warning |
| Missing days, weeks or months in a time series (per group) | completeness | warning |
| Unusual values in a time series: robust z-score (median and MAD), \|z\| > 3.5 | consistency | info |
| Dataset checks from the template (`[[quality_checks]]`, e.g. duplicate payments), only for the views the run read | as the template says | the template's severity |
| Freshness: the latest day of data against the template's `freshness_days` | timeliness | warning |

The checks read every row the queries returned (`state["query_rows"]`, kept in the
workflow state only, not in the step output). `pass` is fine, `info` is worth
knowing, `warning` may affect the answer, `fail` means the answer is not reliable
and makes the run `needs_review`. A check that cannot run is reported as `info`
and never stops the run. The report lists the problems with a recommendation
each; the chat answer says how many there are.

## "I can't do this" log

When a question asks for something the platform cannot do, the Orchestrator
returns it in `cannot_do` with a kind: `capability` (no agent or tool for it yet),
`data` (the data is not there) or `not_allowed` (writes, personal data). The run
answers the rest, the chat answer starts with "Not possible yet: ...", and each
part is stored in `app.capability_gaps` with its run. A refused question is stored
too (kind `data` unless the agent named another). `GET /capability-gaps` lists
them, most recent first: the backlog that real questions write, which tells which
agent to build next. The list of what the platform can and cannot do is
`CAPABILITIES` in `orchestrator.py`; update it when an agent or tool is added.

## Relationship checks

Whether a correlation is needed depends on the question, so the agents decide it
and the code computes it:

| Who | What |
|---|---|
| Orchestrator | Fills `AnalysisPlan.relationship_checks` only when the question asks whether two measures are related ("does late delivery affect reviews?"), in plain words: the two measures and what they are compared across. A distribution, total, ranking or trend gets none. |
| SQL & Data Analysis | Returns both measures as columns of one query (one row per item compared) and names the pair in that query's `correlate`. The reviewer sees it in the approval request. |
| Pandas (`analysis.py`) | Computes the Pearson correlation of exactly those pairs, from at least 10 rows; otherwise a note says why there is none. |
| Insight | Calls a relationship verified only with such a metric; a check without one goes into limitations. |

Before this, every pair of numeric columns was correlated. A real run then
reported "review score is negatively correlated with review count (r = -0.604)":
5 rows of a 1-5 score against its own count, a distribution, not a relationship.

## Analyst Chat Agent (M1 PR 5)

Every analysis has one chat. The user asks about the results there, the way a
stakeholder asks the analyst who did the work. Code: `app/chat/`.

```
message -> recorded (question)
        -> context: the brief + every finished calculation of the analysis
           (plan, SQL, sample rows, column types, metrics, data quality problems,
           report, the charts its report shows now) + which tab is open
        -> one structured LLM call: ChatDecision {action, reply, task, title, cited,
           calculation, charts, new_analysis_brief}
        -> answer                -> number check of the reply, recorded
           clarify               -> one question back, recorded
           offer_calculation     -> "not calculated yet, shall I?", recorded as an offer
           calculate             -> new run of the same analysis (trigger "chat"), started
           edit_charts           -> checked by code, saved as a new report version
           combine_results       -> the Report Agent writes the final report (below)
           suggest_new_analysis  -> recorded with a ready brief; the user decides
```

- **One decision, not a tool loop.** The whole analysis is a few kilobytes, so it
  goes into the prompt; the model only chooses the action and writes the reply.
  Our code carries out the action. This is cheaper and easier to test than an
  agent that calls tools in a loop, and it fits the Gemini free tier.
- **Numbers come from code.** The agent may quote only numbers that are in the
  stored results. `check_text` (`number_check.py`) checks every number of an
  answer against the metrics and query rows it cites (or the whole analysis), the
  same check as for verified findings; the result is in `details.number_check`.
- **New numbers are offered first.** When an answer needs a number that was not
  calculated (another period, branch, breakdown), the agent says so and offers the
  calculation (`offer`, with the task in `details`). Nothing runs yet: the user
  presses "Calculate" (`POST .../messages/{id}/accept`, no LLM call) or says yes in
  the chat. When the user asks for a calculation outright ("calculate ..."), the
  agent starts it at once. Either way the agent writes a
  self-contained task ("Compare Khatai branch net sales in October 2026 with
  September 2026" instead of "and for Khatai?"; the standalone question rewriting
  of conversational BI tools). The task becomes run 2, 3, ... of the analysis with
  `trigger: chat`. It skips the plan approval (the user asked for it in the chat)
  but its SQL waits for approval as usual. The agent also gives it a short title (the
  chip above the canvas). When the run ends, its result is posted in the chat
  (`app/chat/results.py`, called by the runner): the Insight Agent's headline and
  answer, linked to the run, so no extra LLM call is needed; a rejected or failed
  calculation says so there too.
- **Charts can be changed in words.** "Make it a bar chart", "swap the two charts",
  "call it ..." : the agent returns the complete new chart list of one calculation
  (the open tab, unless the user names another). It may only use the queries and
  columns of that calculation, so a chart edit never needs new SQL; if it does, the
  agent offers a calculation instead. Our code checks the list with the same rules as
  the edit panel (`check_edit`) and saves it as a new version of that report
  (`app.report_edits`, `source: chat`), so Undo and Reset work the same way. A list
  the code refuses is explained in the chat and nothing is saved. Unclear which chart
  or what change: the agent asks.
- **Colours are asked for in words too (M1 PR 7f).** "Shade the bars from most to
  least sales", "highlight March in red", "show the top 3", "growth in green, decline
  in red", "make it blue": the agent sets `ChartSpec.colors` (`ChartColors`), a
  colour rule, never a list of colour codes:

  | mode        | what it does                                   | example ask                    |
  |-------------|------------------------------------------------|--------------------------------|
  | `series`    | one hue per value column (`hues`)              | "make it purple"               |
  | `by_value`  | one hue, light to dark by value (`order`)      | "darker where sales are high"  |
  | `highlight` | named categories, `top` n or `bottom` n in a hue, the rest grey | "highlight March"  |
  | `diverging` | positive and negative values in two hues, zero grey | "losses in red"           |

  Hues are seven names (green, blue, orange, purple, red, teal, gray); the agent
  takes the nearest one for other colour words. Shading, highlights and
  positive/negative colours need a bar chart with one value column, so for a line
  the agent switches to bars and says so. Code (`app/agents/chart_colors.py`) checks
  the rule (a highlighted month must be on the chart) and turns it into colours:
  each hue is a ramp of seven steps from light to dark, generated in OKLab, every
  step readable on the light and the dark chart surface (2:1, the middle step 4:1),
  so the screen (`frontend/src/state/chartColors.js`, the same ramps and rules), the
  PDF, PowerPoint and Excel show the same colours. Colour is never the only cue: the
  axis labels and the "Show data" table carry every value.
- **Masked data is a normal answer.** For an uploaded file, the agent reads which
  columns were masked (the file's data notes). A question that needs the real values
  (a person by name, a list of e-mails) gets a plain answer that the column is masked
  and what is possible instead, not a calculation. If a calculation still reaches the
  Orchestrator and its plan says the data cannot answer it, the reason is posted in the
  chat as an answer ("Calculation N is not possible"), and the interface shows the run
  as "Not possible", not as a red error.
- **A different subject is a new analysis, if the user wants.** Only for questions
  that have nothing to do with the analysis; the user can say no and go on.
- **One thing at a time.** While a run of the analysis works, `POST` answers 409.
- **Budget.** Chat answers record their tokens in `app.analysis_messages`; the
  daily token limit counts them. An LLM error is recorded as an `error` message
  the user can read.
- **Trying again.** `retry_message()` answers the question behind the newest `error`
  again, `retry_run()` repeats an ended run as a new run (`details.retry_of`), from the
  start or from the step that did not finish. Nothing is rewritten: errors and old runs
  stay. When a calculation ran again, the final report uses its newest result only.
- **Editing.** The newest question can be edited (`reply(..., edit_of=...)`): the new
  text is a new message with `details.edit_of`, and `current_messages()` leaves the
  replaced question and its answer out of what the agent reads. `change_brief()` does
  the same for the brief: a new main run with a new plan.
- **Invitation.** The Insight Agent also writes `chat_invitation`, one short
  sentence in the language of the analysis that invites the user to ask (the
  interface shows it next to the chat button).

| Path | What it is |
|---|---|
| `app/chat/agent.py` | `ChatDecision`, the prompt, `decide()` |
| `app/chat/context.py` | The analysis as text for the agent; metrics and queries for the number check |
| `app/chat/service.py` | `AnalystChat.reply()`: record, decide, carry out the action; `accept_offer()` |
| `app/chat/results.py` | The result of a finished chat calculation, posted in the chat |
| `app/chat/final_report.py` | Report Agent: `FinalReportText`, the prompt, `write_final_report()` |

## Report Agent: the final report (M1 PR 7d)

An analysis grows by calculations from its chat, each with its own report (a result
tab). The Report Agent brings them together in one final report. It runs when the
user asks for it in the chat, in any words or language ("combine everything",
"hamısını birləşdir", "yekun hesabat hazırla", "сделай итоговый отчёт": the chat agent
recognises the intent, not a phrase), or presses "Combine results" (`POST
/analyses/{id}/final-report`, no chat decision needed).

```
all finished results with a report (at least 2)
  -> context: the same text the chat agent reads (plans, SQL results, metrics,
     data quality, reports, charts)
  -> one structured LLM call: FinalReportText {headline, summary, takeaways
     [{statement, calculations}], recommendations, next_questions}
  -> number check of the headline, summary and each takeaway (number_check.py)
  -> app.final_reports (a new version) + a final_report chat message (its tokens)
```

- **It writes only what no single report has.** The overall answer (BLUF: answer
  first), takeaways across results (each names the calculations it rests on;
  unknown numbers are dropped), recommendations and open questions. The sections
  below it are each result's own report, read from the run history when the report
  is shown, so a chart edit in a result tab shows in the final report too (and the
  other way round).
- **Numbers come from code**, as everywhere: the agent may quote only stored numbers,
  and our code marks the ones it cannot find.
- **Versions.** Each combine adds a version; the newest is shown. When results finish
  after it, `new_results` lists them and the interface offers "Update final report".
- **Combining separate analyses** (several briefs in one report) is the Dashboards
  stage, not this.

## Excel Agent (M1 PR 6)

The user uploads an Excel or CSV file and analyses it like a database. Most of the
work happens once, at upload (`app/uploads/`), not in every run:

```
upload -> read every sheet (Pandas + openpyxl)      reader.py
       -> clean headers, detect numbers and dates
       -> mask personal data                         pii.py
       -> one DuckDB database file, compressed,      store.py
          stored in app.uploads (the original file is not kept)

run    -> Excel Agent: open the file read-only with DuckDB, profile it    agents/excel.py
       -> Orchestrator -> SQL & Data Analysis -> Data Quality -> Insight (unchanged)
```

- **DuckDB** is an analytical SQL engine that runs inside the API process (no
  server). Each upload is a DuckDB database with a schema `upload` and one table per
  sheet. `DuckDbDataSource` (`app/datasource/duckdb.py`) follows the same contract
  as PostgreSQL, so the agents, the SQL guard, the approval card and the Pandas
  metrics work unchanged. See [data-source-layer.md](data-source-layer.md#duckdb-uploaded-files).
- **The Excel Agent is code only** (no LLM call): it counts the rows of every table,
  reads the period of the date column and lists the masked columns. Its output
  (`FileProfile`) goes to the Orchestrator and is shown on the canvas.
- **Headers.** `Müştəri adı` becomes `musteri_adi`, `Net Sales (AZN)` becomes
  `net_sales_azn`; the original header is the column comment, which the agents see
  in the schema.
- **Types.** Text columns whose values are numbers (`1 234,50`, `1,234.50`) or dates
  (`31.12.2026`, `2026-12-31`, `12/31/2026`) are converted, so SQL can sum and
  compare them. Codes with leading zeros (`007`) stay text.

### Personal data

Masked at upload, before anything is stored or sent to an LLM (the approach of
data loss prevention tools such as Microsoft Presidio and Google Cloud DLP, kept
small):

| Found by | Examples | Masked |
|---|---|---|
| Column name | `email`, `phone`/`telefon`, `customer_name`/`musteri_adi`, `ad`, `soyad`, `address`/`unvan`, `iban`, `passport`, `fin` | the whole column |
| Value | e-mail addresses, international phone numbers (`+994 50 123 45 67`), card numbers (Luhn check) inside any other text | the match |

A value becomes a token such as `email_3f2a9c1d`: a keyed hash (HMAC) of the value.
The same value gets the same token in the whole file, so the agents can still
count customers, group by them and join sheets on them. The key is random per
upload and thrown away, so nobody can turn a token back into the value or link two
uploads. Codes (`customer_id`, `client_code`) and names of things (`product_name`,
`branch_name`) are not masked. The profile lists every masked column.

### Limits

10 MB per file (`UPLOAD_MAX_BYTES`), 10 sheets, 200,000 rows and 200 columns per
sheet. Queries have the same row limit and timeout as database queries.

## Events (stored in `app.run_events`)

`run_started`, `node_started`, `log`, `node_completed` / `node_failed`, `node_skipped`,
`data_passed`, `awaiting_approval`, `approval_received`, `cancel_requested`, `run_completed`. Every LLM call is a `log`
event with its model, tokens and duration. Phase 5 streams these events over SSE
([live-events.md](live-events.md)); the UI changes node states only from them.

## LLM layer and budget guard

- `create_chat_model(settings, model)` picks the model class for `LLM_PROVIDER`: Gemini, or a
  company's own model behind the OpenAI format ([models.md](models.md)). Agents only see `structured(node, Schema, system, user)`.
- Structured output (`with_structured_output(method="json_schema")`): the model
  answers in the shape of a Pydantic model; an invalid answer gets one retry with
  the validation error.
- `TokenBudget` checks `LLM_MAX_TOKENS_PER_RUN` and `LLM_DAILY_TOKEN_LIMIT` before
  every call (today's usage comes from `app.runs` and the chat answers in
  `app.analysis_messages`). Thinking tokens are counted as
  output tokens. `LLM_MAX_OUTPUT_TOKENS` and `LLM_THINKING_BUDGET` cap each call.
- Cost estimate: when a run ends, `app.runs.cost_estimate_usd` = input tokens x input
  price + output tokens x output price (paid-tier prices per 1M tokens from
  `app/llm/pricing.py`, overridable with `LLM_PRICES`), also in the `run_completed` event.
  Tokens a fallback model used are priced at that model's price.
- Model fallback: when the provider says a model is overloaded (503) or out of
  quota (429), the same call goes to the next model (`LLM_FALLBACK_MODELS`, by
  default the other models of `LLM_ALLOWED_MODELS`) and the run stays on it. A
  model with a fallback retries only `LLM_RETRIES_BEFORE_FALLBACK` times (default
  1), so a busy model is left after seconds. The switch is a warning `log` event
  ("gemini-flash-lite-latest is overloaded (503); switched to gemini-flash-latest
  for the rest of this run"). Other errors do not fall back. This is the fallback
  pattern of LLM gateways such as LiteLLM and OpenRouter.
- Provider errors become short messages; the details stay in the server log. A 429
  says which limit it was (`app/llm/limits.py` reads Google's quota id): too many
  requests in one minute (with the seconds to wait), or the daily quota is used up
  (with the reset time: midnight Pacific time, 12:00 in Baku in winter, 11:00 in
  summer). A 429 without details stays general. When every model is busy, the message
  names the one that is free again first.

## Checkpointer

The API uses `PostgresSaver` (langgraph-checkpoint-postgres) on the app schema
(`app/workflow/checkpoints.py`, migration 006): paused runs survive restarts. The
terminal script and most tests use `InMemorySaver`. Both may only rebuild the
workflow's own classes (`CHECKPOINT_TYPES`), so loading a checkpoint never creates
arbitrary objects. The agents did not change: only the checkpointer did.

## Try it

From `backend/` (uses real LLM calls):

```
python scripts/run_question.py "Analyze why customer delivery delays increased during the last three months."
python scripts/run_question.py --auto-approve --model gemini-flash-lite-latest "..."
```

At the approval prompt: `y` approves, `n` rejects, any other text rejects with
that feedback and the agent writes new SQL.

Gemini's free tier allows only a few requests per day per model (20 for
`gemini-flash-latest` at the time of writing); one run makes at least 3.

## Tests

| File | Needs the database | What it checks |
|---|---|---|
| `test_llm.py` | no | Budget limits, structured calls, retry, error messages, provider factory |
| `test_analysis.py` | no | Pandas metrics for time series, groups, single rows, empty results, correlations |
| `test_workflow.py` | yes | Every run path with a fake LLM: approve, feedback, reject, guard errors, database errors, attempt limit, unanswerable, crash, needs_review, budget, checkpoint types |
