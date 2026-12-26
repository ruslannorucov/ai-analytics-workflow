# User guide

For analysts. You ask a question in your own words, the platform plans the analysis, writes the SQL, and explains the result.
You decide twice: about the plan, and about the SQL.

## First login

The owner sends you a link. It works once, for 7 days. Choose a password of at least 15 characters; a sentence is easier to
remember than symbols. Lost it? Ask the owner for a new link.

## An analysis

1. **New analysis.** Choose the data source, or upload an Excel or CSV file (up to 10 MB).
2. **Write the question**: what you want to know, the period, and what to compare.
3. **Read the plan.** Is something missing or wrong? Say it under the plan and choose *Change the plan*. No data is read before
   you choose *Start analysis*.
4. **Read the SQL, then *Approve and run*.** Look at three things: the period, the filters, and what is counted. With *Reject
   with feedback* you say what is wrong, and it is written again.
5. **Read the report**: the answer first, then numbers, charts, findings and recommendations. At the end: how it was
   calculated and the SQL that ran.

The workflow shows what works right now. Click on a step to see what it got and what it gave.

### A good question

| Instead of | Write |
|---|---|
| How are the payments? | How did the collected amount change by month in 2026? Compare the branches. |
| Why is it bad? | Why did kept promises fall in October? Compare the collectors and the days overdue. |
| Show everything | Which 10 branches have the highest share of overdue loans at the end of November? |

## How far to trust the result

- The numbers come from your database by the SQL you approved. The AI does not calculate them.
- The explanation is written by the AI. **Key findings** are checked against the numbers. **Possible causes** are ideas to
  check, not results.
- Read "Data quality and limitations". It tells you about missing days, duplicates and rows that were cut.
- Before a decision, compare one number with a report you know.

## Keep asking

**Your analyst**, the chat beside the report, answers from the results. If a question needs new data, it offers a new analysis.
Charts can be changed: another type, other columns, another title. The values stay those of the query.

**Export** makes a PDF to read, a PowerPoint with charts you can edit, or an Excel file with the data and the SQL. An export
leaves the platform: treat it like any other file with bank data.

## Dashboards

- **Add to dashboard** under a chart puts it on a dashboard. Or write under **New dashboard** what it should show: the
  platform takes the charts that exist and asks before it starts new analyses.
- Every night the numbers are calculated again, and each card gets a short comment.
- Filter by date and by fields at the top, on one card, or by a click on a chart. Your filter is only for you until you save it for everyone.

## Good to know

- Your team sees your analyses, dashboards and files. Other teams do not.
- Do not type names, phone numbers or identity codes into a question. It is stored and goes to the AI model.
- Some columns are hidden because they are personal. The platform says so when a question needs one.
- The owner can see who asked, approved and exported what.

| You see | What it means |
|---|---|
| "Not possible with this data" | the data source has no such column; the text says what is missing |
| the analysis waits | it is your turn: a plan or SQL to approve |
| it stopped at a limit of tokens | the question was too large: ask for less at once, or tomorrow |
| a query took too long | ask for a shorter period |
