# Quality evaluation (M0)

The unit tests use a fake LLM: they prove that the code works, not that the
answers are good. The evaluation asks the real agents 25 known questions and
checks the answers against numbers that our own SQL computes. Run it before and
after a change to prompts, agents or the model: if the pass rate drops, the
change made the answers worse.

Files: `backend/evals/cases.json` (the questions), `backend/evals/harness.py`
(scoring), `backend/scripts/run_evals.py` (command line), `.github/workflows/evals.yml`
(the same on GitHub Actions).

## The questions

| Kind | Cases | Passes when |
|---|---|---|
| Answer with a reference (20) | Totals, averages, shares, rankings, a correlation, a month, two periods; one in Azerbaijani, one in Portuguese | The run completes; every value of the case's reference SQL is in the data the agents retrieved (`data_correct`) and in the answer the user reads (`answer_mentions`); no number of a verified finding is missing from the analysis (`numbers_verified`) |
| Open question (1) | The demo question about delivery delays | The run completes with verified findings whose numbers are in the analysis |
| Refuse (3) | Weather, "delete orders", names and phone numbers | The Orchestrator declines and no SQL runs |

A reference SQL returns one row: numeric columns are expected numbers, text
columns are expected names (`SP`, `health_beauty`, `2017-11`, which also matches
"November 2017"). Numbers match within the case's relative tolerance (default
0.5 %), so "6.8 %" matches 6.77 when the tolerance allows it. The SQL is
approved automatically. Eval runs are stored with "[eval]" questions and hidden
from the history list.

## Run it

From `backend/` with `GEMINI_API_KEY` and the database URLs set:

```
python scripts/run_evals.py --model gemini-flash-lite-latest
python scripts/run_evals.py --ids orders-total,refuse-weather      # some cases
python scripts/run_evals.py --limit 5                              # the first 5
python scripts/run_evals.py --skip-done evals/results/latest.json  # continue another day
```

Results: `evals/results/<time>.json` and `.md` (also `latest.*`, not committed).
Each case makes 3-4 LLM calls, so a full run is about 90 calls: on the free
Gemini tier spread it over days with `--limit` or `--ids` and `--skip-done`.

On GitHub: add the repository secret `GEMINI_API_KEY`, then Actions > Evaluate
answers > Run workflow. It uses a throwaway PostgreSQL with the Olist data, so
nothing is written to Supabase; the table appears on the run's summary page.

## Baseline

2026-12-20, `gemini-flash-lite-latest`, local PostgreSQL with the Olist data:
**23 of 25 passed (92 %)**, 191,823 tokens, cost estimate $0.12 at paid prices.

| Failed case | What happened |
|---|---|
| `orders-first-half-growth` | Answered with monthly counts instead of the two half-year totals (14,611 and 41,187). |
| `review-score-2018-pt` | Answered with monthly averages (3.73 to 4.29) instead of the 2018 average (4.07). |

Both failures are the same habit: the SQL Agent breaks a period down by month
even when the question asks for one number for the whole period. That is the
first candidate for a prompt improvement; the evaluation then shows whether it
helped without breaking the other cases.

The first run also showed why the number check distinguishes `found_elsewhere`
from `unmatched`: a finding quoted the item count of the same row as the cited
sales total. The number was right, only the citation was incomplete, so it is
now noted instead of sending the run to review.

# Chat evaluation (M1)

The chat is tested on its own: 31 messages about one fixed analysis, each sent
once to the real Analyst Chat Agent, with one calculation open on screen. The
analysis (`backend/evals/chat_fixture.py`) has two finished calculations written
out from real Olist results: the monthly late delivery rate with its change from
the month before (a line chart), and the late rate of the ten worst states in
2018 (horizontal bars). One LLM call per case and no database, so a full run is
31 requests, about 4,000 tokens each.

Files: `backend/evals/chat_cases.json` (the messages), `backend/evals/chat_harness.py`
(scoring), `backend/scripts/run_chat_evals.py` (command line), the "chat" suite of
`.github/workflows/evals.yml`.

## The messages

| Kind | Cases | Passes when |
|---|---|---|
| Chart colours (19) | One colour, a gradient by value (both directions), highlight a month, a state, the top or bottom n, positive/negative change, back to the default; in English, Azerbaijani, Russian and Portuguese; a colour that is not one of the hues ("navy"); a gradient asked for on a line; the other tab named | `edit_charts` on the right calculation; the chart list passes the same check as a save; the changed chart has the expected type, values and colour rule (mode, hues, highlighted categories, top/bottom, order) |
| Combine (6) | "Combine all the results", "Hamısını birləşdir", "Yekun hesabat hazırla", Russian, Portuguese, "put everything together for my manager" | `combine_results` |
| Other actions (6) | A question the results answer, a new breakdown, "calculate ...", another subject, "Change it." | `answer` with every number in the stored results; `offer_calculation` / `calculate` with a task; `suggest_new_analysis`; `clarify` |

A case may give earlier chat turns (`history`) and the charts a calculation
shows now (`charts`, e.g. after an earlier highlight). The unit tests check that
a perfect decision passes every case, so a failure is the model's, not the
case's.

## Run it

From `backend/` with `GEMINI_API_KEY` set (the database URLs must be set but are
not used):

```
python scripts/run_chat_evals.py --model gemini-flash-lite-latest
python scripts/run_chat_evals.py --ids combine-az,highlight-month-az
python scripts/run_chat_evals.py --skip-done evals/results/chat-latest.json   # rerun cases that crashed (503)
```

Results: `evals/results/chat-<time>.json` and `.md` (also `chat-latest.*`, not
committed); each case records the model that answered, since a busy model hands
the call to its fallback. On GitHub: Actions > Evaluate answers > Run workflow,
suite "chat".

## Baseline

2026-12-23, `gemini-flash-lite-latest`: **31 of 31 passed (100 %)**, 125,232
tokens (about 4,000 per case). Every decision was right on the first answer the
model gave; 8 cases had to be sent again because Gemini answered "high demand"
(503), which the command line does with `--skip-done`.

What the model did well, beyond the action: it turned the monthly line into bars
before shading or highlighting it and said so; "navy" became blue with a note
that navy is not available; "highlight February and March on the monthly chart"
changed calculation 1 although calculation 2 was open; the replies were in the
language of the message (Azerbaijani, Russian, Portuguese). The cases with
`gemini-flash-latest` are still to run (its free tier allows 20 requests a day).
