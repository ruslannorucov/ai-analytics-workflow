# AI agents (Phase 4)

Three agents answer a question together. LangGraph runs them as a graph, keeps the
run's state between steps, and pauses the run while a human approves the SQL.

```
question
   |
   v
Orchestrator Agent ------------> SQL & Data Analysis Agent ---------------> Insight Agent ---> answer
 AnalysisPlan        "Analysis plan"   write_sql -> review_sql -> run_sql   "Query results    InsightReport
                                          ^   (interrupt:     |              and metrics"
                                          |    human approval)|
                                          +-- guard error / rejection with feedback / database error
```

## Code map

| Path | What it is |
|---|---|
| `app/workflow/definition.py` | The graph structure (nodes, edges), shared with `GET /workflow` |
| `app/workflow/graph.py` | Builds the LangGraph graph from the definition; wraps every agent with recording and error handling |
| `app/workflow/runner.py` | `WorkflowRunner`: `submit`, `start`, `resume` a run; maps the end state to a run status |
| `app/workflow/recorder.py` | `RunRecorder`: writes steps, statuses and events to the run history |
| `app/workflow/events.py` | Event types (`run_started`, `node_started`, `awaiting_approval`, ...) |
| `app/agents/state.py` | `WorkflowState` (shared memory of a run) and the SQL approval models |
| `app/agents/orchestrator.py` | Orchestrator Agent |
| `app/agents/sql_analysis.py` | SQL & Data Analysis Agent (a subgraph with the approval pause) |
| `app/agents/analysis.py` | Pandas metrics computed from query results |
| `app/agents/insight.py` | Insight Agent and the evidence check |
| `app/llm/` | Provider-independent LLM layer and the budget guard |
| `scripts/run_question.py` | Ask a question from the terminal |

## Language of the answer

The interface is English, but the agents answer in the language of the question
(`app/agents/language.py`). Ask in Azerbaijani and the plan, the SQL explanations
in the approval card, the answer, findings and follow-up questions come back in
Azerbaijani. View names, column names, SQL and metric names stay in English.

## How a run works

1. `WorkflowRunner.submit(question)` records the run (`app.runs`) and starts the graph
   with `thread_id = run id`.
2. **Orchestrator** reads the approved schema and returns `OrchestratorDecision`
   (structured output): can the data answer the question, and the `AnalysisPlan`.
   Unanswerable questions end the run as `failed` with the reason.
3. **SQL & Data Analysis** (subgraph):
   - `write_sql`: the LLM proposes 1-4 queries (`SqlProposal`). Each one passes the
     SQL guard (`DataSource.validate_query`) first; guard errors go back to the LLM.
   - `review_sql`: `interrupt()` pauses the run with an approval request (guarded
     SQL, tables, row limit, approach). The run status becomes `awaiting_approval`.
   - Resume with `ApprovalDecision`: approved, rejected with feedback (new SQL), or
     rejected without feedback (run ends as `rejected`).
   - `run_sql`: runs exactly the approved SQL, then `analysis.profile()` computes
     named metrics (`q1_late_rate_pct_latest`, ...) with Pandas, including the
     Pearson correlation of every pair of numeric columns when the result has at
     least 10 rows (`q1_corr_avg_review_score_vs_late_delivery_rate`). A claim that
     two measures are related is verified only with such a metric; a grouping
     column against its own row count (a distribution) is never reported as one.
   - At most `SQL_MAX_ATTEMPTS` SQL generations per run.
4. **Insight** turns the results into an `InsightReport`. Every verified finding
   must cite metric names or query purposes that exist; otherwise the run ends as
   `needs_review`.

Resuming after `interrupt()` runs the interrupted node again from its first line.
That is why the LLM call (`write_sql`) and the pause (`review_sql`) are separate
nodes: resuming never calls the LLM again.

## Run statuses

| Run status | When |
|---|---|
| `completed` | Insight Agent finished and every finding has valid evidence |
| `needs_review` | Finished, but evidence is missing or the data hit a row limit |
| `awaiting_approval` | Paused before SQL runs |
| `rejected` | The reviewer rejected the SQL without feedback |
| `failed` | An agent failed (LLM error, budget, no valid SQL, unanswerable question) |

## Events (stored in `app.run_events`)

`run_started`, `node_started`, `log`, `node_completed` / `node_failed`, `data_passed`,
`awaiting_approval`, `approval_received`, `run_completed`. Every LLM call is a `log`
event with its model, tokens and duration. Phase 5 streams these events over SSE
([live-events.md](live-events.md)); the UI changes node states only from them.

## LLM layer and budget guard

- `create_chat_model(settings, model)` picks the LangChain class for `LLM_PROVIDER`
  (Gemini today). Agents only see `structured(node, Schema, system, user)`.
- Structured output (`with_structured_output(method="json_schema")`): the model
  answers in the shape of a Pydantic model; an invalid answer gets one retry with
  the validation error.
- `TokenBudget` checks `LLM_MAX_TOKENS_PER_RUN` and `LLM_DAILY_TOKEN_LIMIT` before
  every call (today's usage comes from `app.runs`). Thinking tokens are counted as
  output tokens. `LLM_MAX_OUTPUT_TOKENS` and `LLM_THINKING_BUDGET` cap each call.
- Provider errors become short messages (quota 429, overload 503); the details stay
  in the server log.

## Checkpointer

`InMemorySaver` keeps paused runs in the process memory; a paused run is lost when
the process stops. It may only rebuild the workflow's own classes
(`CHECKPOINT_TYPES`), so loading a checkpoint never creates arbitrary objects.
A database checkpointer can replace it later without changing the agents.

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
