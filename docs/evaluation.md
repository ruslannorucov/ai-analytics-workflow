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
