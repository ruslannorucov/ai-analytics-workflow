-- 029: Approved analytical views of the trial bank (package bank-trial).
-- The agents read only these views, and every view and column carries a COMMENT that the Data
-- Source Layer passes to the LLM as documentation. Words such as "overdue" are defined here once,
-- so every question uses the same definitions.

CREATE SCHEMA trial_bank_views;
REVOKE ALL ON SCHEMA trial_bank_views FROM PUBLIC;
COMMENT ON SCHEMA trial_bank_views IS 'Approved, documented views of the trial bank (fictional, synthetic data).';

-- branches -------------------------------------------------------------------
CREATE VIEW trial_bank_views.branches AS
SELECT b.branch_id,
       b.name AS branch,
       b.region,
       b.opened_on
FROM trial_bank.branches b;

COMMENT ON VIEW trial_bank_views.branches IS 'Branches of the bank. One row per branch.';
COMMENT ON COLUMN trial_bank_views.branches.branch_id IS 'Branch key.';
COMMENT ON COLUMN trial_bank_views.branches.branch IS 'Branch name, used in every other view.';
COMMENT ON COLUMN trial_bank_views.branches.region IS 'Region: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';
COMMENT ON COLUMN trial_bank_views.branches.opened_on IS 'Date the branch opened.';

-- customers ------------------------------------------------------------------
CREATE VIEW trial_bank_views.customers AS
SELECT c.customer_id,
       c.segment,
       CASE WHEN 2026 - c.birth_year < 30 THEN 'under 30' WHEN 2026 - c.birth_year < 45 THEN '30-44' WHEN 2026 - c.birth_year < 60 THEN '45-59' ELSE '60+' END AS age_band,
       c.region,
       c.income_band,
       c.customer_since
FROM trial_bank.customers c;

COMMENT ON VIEW trial_bank_views.customers IS 'Customers with a loan (no names, phone numbers or identity codes). One row per customer.';
COMMENT ON COLUMN trial_bank_views.customers.customer_id IS 'Customer key, matches loans.customer_id.';
COMMENT ON COLUMN trial_bank_views.customers.segment IS '''salaried'', ''self_employed'', ''pensioner'' or ''business_owner''.';
COMMENT ON COLUMN trial_bank_views.customers.age_band IS 'Age band in 2026: ''under 30'', ''30-44'', ''45-59'' or ''60+''.';
COMMENT ON COLUMN trial_bank_views.customers.region IS 'Region where the customer lives.';
COMMENT ON COLUMN trial_bank_views.customers.income_band IS 'Monthly income in AZN: ''under 600'', ''600-1200'', ''1200-2500'' or ''over 2500''. NULL when it was not recorded.';
COMMENT ON COLUMN trial_bank_views.customers.customer_since IS 'Date the person became a customer.';

-- loans ----------------------------------------------------------------------
CREATE VIEW trial_bank_views.loans AS
SELECT l.loan_id,
       l.customer_id,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region,
       l.amount,
       l.annual_rate,
       l.term_months,
       l.disbursed_on,
       l.due_day,
       l.auto_debit,
       CASE WHEN l.written_off_on IS NOT NULL THEN 'written_off' WHEN l.closed_on IS NOT NULL THEN 'closed' ELSE 'open' END AS status,
       l.closed_on,
       l.written_off_on,
       l.written_off_amount,
       COALESCE(m.outstanding_principal, 0) AS outstanding_principal,
       COALESCE(m.overdue_amount, 0) AS overdue_amount,
       COALESCE(m.days_past_due, 0) AS days_past_due,
       CASE WHEN COALESCE(m.days_past_due, 0) = 0 THEN 'current' WHEN COALESCE(m.days_past_due, 0) <= 30 THEN '1-30' WHEN COALESCE(m.days_past_due, 0) <= 60 THEN '31-60' WHEN COALESCE(m.days_past_due, 0) <= 90 THEN '61-90' ELSE '90+' END AS overdue_bucket
FROM trial_bank.loans l
JOIN trial_bank.branches b ON b.branch_id = l.branch_id
LEFT JOIN trial_bank.month_ends m ON m.loan_id = l.loan_id AND m.as_of = (SELECT max(until) FROM trial_bank.loaded);

COMMENT ON VIEW trial_bank_views.loans IS 'Every loan with its terms and its position on the newest day of the data. One row per loan. Loans that were over before 2025 are not included. For the position in the past use portfolio.';
COMMENT ON COLUMN trial_bank_views.loans.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.loans.customer_id IS 'Customer key.';
COMMENT ON COLUMN trial_bank_views.loans.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.loans.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.loans.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.loans.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';
COMMENT ON COLUMN trial_bank_views.loans.amount IS 'Amount paid out, in AZN.';
COMMENT ON COLUMN trial_bank_views.loans.annual_rate IS 'Interest rate in % a year.';
COMMENT ON COLUMN trial_bank_views.loans.term_months IS 'Number of monthly installments.';
COMMENT ON COLUMN trial_bank_views.loans.disbursed_on IS 'Date the loan was paid out.';
COMMENT ON COLUMN trial_bank_views.loans.due_day IS 'Day of the month on which the installments are due (5, 10, 15, 20, 25 or 28).';
COMMENT ON COLUMN trial_bank_views.loans.auto_debit IS 'True when installments are taken from the customer''s account automatically.';
COMMENT ON COLUMN trial_bank_views.loans.status IS '''open'', ''closed'' (fully repaid) or ''written_off'' (unpaid for 360 days).';
COMMENT ON COLUMN trial_bank_views.loans.closed_on IS 'Date the loan was fully repaid. NULL otherwise.';
COMMENT ON COLUMN trial_bank_views.loans.written_off_on IS 'Date the loan was written off. NULL otherwise.';
COMMENT ON COLUMN trial_bank_views.loans.written_off_amount IS 'Unpaid principal when it was written off, in AZN.';
COMMENT ON COLUMN trial_bank_views.loans.outstanding_principal IS 'Unpaid principal today, in AZN. 0 when the loan is closed or written off.';
COMMENT ON COLUMN trial_bank_views.loans.overdue_amount IS 'Installments that are due and unpaid today, in AZN.';
COMMENT ON COLUMN trial_bank_views.loans.days_past_due IS 'Days since the oldest unpaid installment was due. 0 = nothing is overdue.';
COMMENT ON COLUMN trial_bank_views.loans.overdue_bucket IS '''current'', ''1-30'', ''31-60'', ''61-90'' or ''90+'' days past due today.';

-- portfolio ------------------------------------------------------------------
CREATE VIEW trial_bank_views.portfolio AS
SELECT m.as_of,
       (m.as_of + 1) = date_trunc('month', m.as_of + 1)::date AS is_month_end,
       m.loan_id,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region,
       l.disbursed_on,
       m.outstanding_principal,
       m.overdue_amount,
       m.days_past_due,
       CASE WHEN m.days_past_due = 0 THEN 'current' WHEN m.days_past_due <= 30 THEN '1-30' WHEN m.days_past_due <= 60 THEN '31-60' WHEN m.days_past_due <= 90 THEN '61-90' ELSE '90+' END AS overdue_bucket,
       m.days_past_due > 30 AS is_overdue_30,
       m.days_past_due > 90 AS is_non_performing
FROM trial_bank.month_ends m
JOIN trial_bank.loans l ON l.loan_id = m.loan_id
JOIN trial_bank.branches b ON b.branch_id = l.branch_id;

COMMENT ON VIEW trial_bank_views.portfolio IS 'The loan book at the end of every month since January 2025, and on the newest day. One row per date and open loan. Never add up several dates: pick one, or group by as_of.';
COMMENT ON COLUMN trial_bank_views.portfolio.as_of IS 'The last day of a month; for the running month the newest day of the data.';
COMMENT ON COLUMN trial_bank_views.portfolio.is_month_end IS 'False for the running month, whose position is not final.';
COMMENT ON COLUMN trial_bank_views.portfolio.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.portfolio.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.portfolio.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.portfolio.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.portfolio.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';
COMMENT ON COLUMN trial_bank_views.portfolio.disbursed_on IS 'Date the loan was paid out.';
COMMENT ON COLUMN trial_bank_views.portfolio.outstanding_principal IS 'Unpaid principal on that date, in AZN.';
COMMENT ON COLUMN trial_bank_views.portfolio.overdue_amount IS 'Installments due and unpaid on that date, in AZN.';
COMMENT ON COLUMN trial_bank_views.portfolio.days_past_due IS 'Days since the oldest unpaid installment was due. 0 = nothing overdue.';
COMMENT ON COLUMN trial_bank_views.portfolio.overdue_bucket IS '''current'', ''1-30'', ''31-60'', ''61-90'' or ''90+'' days past due.';
COMMENT ON COLUMN trial_bank_views.portfolio.is_overdue_30 IS 'True when more than 30 days past due (portfolio at risk, PAR30).';
COMMENT ON COLUMN trial_bank_views.portfolio.is_non_performing IS 'True when more than 90 days past due (non-performing loan, NPL).';

-- installments ---------------------------------------------------------------
CREATE VIEW trial_bank_views.installments AS
SELECT i.loan_id,
       i.installment_no,
       i.due_on,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region,
       l.disbursed_on,
       l.due_day,
       l.auto_debit,
       i.principal + i.interest AS amount_due,
       i.principal,
       i.interest,
       i.paid_amount,
       i.paid_on,
       GREATEST(COALESCE(i.paid_on, d.until) - i.due_on, 0) AS days_late,
       GREATEST(COALESCE(i.paid_on, d.until) - i.due_on, 0) > 5 AS was_late
FROM trial_bank.installments i
JOIN trial_bank.loans l ON l.loan_id = i.loan_id
JOIN trial_bank.branches b ON b.branch_id = l.branch_id
CROSS JOIN trial_bank.loaded d;

COMMENT ON VIEW trial_bank_views.installments IS 'Installments that have come due since January 2025 (and later ones paid in advance). One row per loan and installment.';
COMMENT ON COLUMN trial_bank_views.installments.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.installments.installment_no IS 'Number of the installment, from 1.';
COMMENT ON COLUMN trial_bank_views.installments.due_on IS 'Date it was due.';
COMMENT ON COLUMN trial_bank_views.installments.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.installments.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.installments.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.installments.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';
COMMENT ON COLUMN trial_bank_views.installments.disbursed_on IS 'Date the loan was paid out.';
COMMENT ON COLUMN trial_bank_views.installments.due_day IS 'Day of the month on which it is due.';
COMMENT ON COLUMN trial_bank_views.installments.auto_debit IS 'True when it is taken from the account automatically.';
COMMENT ON COLUMN trial_bank_views.installments.amount_due IS 'Amount of the installment, in AZN.';
COMMENT ON COLUMN trial_bank_views.installments.principal IS 'Part that repays the loan, in AZN.';
COMMENT ON COLUMN trial_bank_views.installments.interest IS 'Interest part, in AZN.';
COMMENT ON COLUMN trial_bank_views.installments.paid_amount IS 'Paid so far, in AZN.';
COMMENT ON COLUMN trial_bank_views.installments.paid_on IS 'Date it was fully paid. NULL while something is missing.';
COMMENT ON COLUMN trial_bank_views.installments.days_late IS 'Days between the due date and the full payment (or today, when it is unpaid). 0 = on time.';
COMMENT ON COLUMN trial_bank_views.installments.was_late IS 'True when it was paid, or is unpaid, more than 5 days after the due date.';

-- payments -------------------------------------------------------------------
CREATE VIEW trial_bank_views.payments AS
SELECT p.payment_id,
       p.loan_id,
       p.paid_at::date AS paid_on,
       p.paid_at,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region,
       p.amount,
       p.channel AS payment_channel,
       p.overdue_part,
       p.days_past_due,
       CASE WHEN p.days_past_due = 0 THEN 'current' WHEN p.days_past_due <= 30 THEN '1-30' WHEN p.days_past_due <= 60 THEN '31-60' WHEN p.days_past_due <= 90 THEN '61-90' ELSE '90+' END AS overdue_bucket
FROM trial_bank.payments p
JOIN trial_bank.loans l ON l.loan_id = p.loan_id
JOIN trial_bank.branches b ON b.branch_id = l.branch_id;

COMMENT ON VIEW trial_bank_views.payments IS 'Payments of customers. One row per payment. A few were recorded twice (same loan, time and amount).';
COMMENT ON COLUMN trial_bank_views.payments.payment_id IS 'Payment key.';
COMMENT ON COLUMN trial_bank_views.payments.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.payments.paid_on IS 'Date of the payment.';
COMMENT ON COLUMN trial_bank_views.payments.paid_at IS 'Date and time of the payment (Baku time).';
COMMENT ON COLUMN trial_bank_views.payments.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.payments.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.payments.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.payments.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';
COMMENT ON COLUMN trial_bank_views.payments.amount IS 'Amount paid, in AZN.';
COMMENT ON COLUMN trial_bank_views.payments.payment_channel IS '''auto_debit'', ''mobile_app'', ''terminal'' or ''branch''.';
COMMENT ON COLUMN trial_bank_views.payments.overdue_part IS 'The part that repaid overdue debt, in AZN. This is what was collected; 0 for a payment on time.';
COMMENT ON COLUMN trial_bank_views.payments.days_past_due IS 'Days past due just before the payment. 0 = nothing was overdue.';
COMMENT ON COLUMN trial_bank_views.payments.overdue_bucket IS '''current'', ''1-30'', ''31-60'', ''61-90'' or ''90+'' days past due before the payment.';

-- contacts -------------------------------------------------------------------
CREATE VIEW trial_bank_views.contacts AS
SELECT t.contact_id,
       t.loan_id,
       t.contacted_at::date AS contacted_on,
       t.contacted_at,
       EXTRACT(hour FROM t.contacted_at)::int AS hour,
       k.code AS collector_code,
       k.team,
       t.channel AS contact_channel,
       t.result,
       t.result IN ('promise', 'refused', 'asked_to_call_later') AS customer_reached,
       t.days_past_due,
       CASE WHEN t.days_past_due = 0 THEN 'current' WHEN t.days_past_due <= 30 THEN '1-30' WHEN t.days_past_due <= 60 THEN '31-60' WHEN t.days_past_due <= 90 THEN '61-90' ELSE '90+' END AS overdue_bucket,
       t.overdue_amount,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region
FROM trial_bank.contacts t
JOIN trial_bank.collectors k ON k.collector_id = t.collector_id
JOIN trial_bank.loans l ON l.loan_id = t.loan_id
JOIN trial_bank.branches b ON b.branch_id = l.branch_id;

COMMENT ON VIEW trial_bank_views.contacts IS 'What the collection teams did to reach customers with overdue debt. One row per message, call, visit or letter.';
COMMENT ON COLUMN trial_bank_views.contacts.contact_id IS 'Contact key.';
COMMENT ON COLUMN trial_bank_views.contacts.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.contacts.contacted_on IS 'Date of the contact.';
COMMENT ON COLUMN trial_bank_views.contacts.contacted_at IS 'Date and time of the contact (Baku time).';
COMMENT ON COLUMN trial_bank_views.contacts.hour IS 'Hour of the day, 9 to 19.';
COMMENT ON COLUMN trial_bank_views.contacts.collector_code IS 'Employee who made the contact, by code (no names).';
COMMENT ON COLUMN trial_bank_views.contacts.team IS 'Collection team: ''early'' (1-30 days past due), ''late'' (31-90) or ''legal'' (over 90).';
COMMENT ON COLUMN trial_bank_views.contacts.contact_channel IS '''sms'', ''call'', ''visit'' or ''letter''. Only calls and visits can reach a person.';
COMMENT ON COLUMN trial_bank_views.contacts.result IS '''promise'', ''refused'', ''asked_to_call_later'', ''wrong_number'', ''no_answer'' (call), ''not_at_home'' (visit) or ''delivered'' (message, letter). NULL: not recorded.';
COMMENT ON COLUMN trial_bank_views.contacts.customer_reached IS 'True when the collector spoke with the customer. NULL when the result is missing.';
COMMENT ON COLUMN trial_bank_views.contacts.days_past_due IS 'Days past due on that day.';
COMMENT ON COLUMN trial_bank_views.contacts.overdue_bucket IS '''1-30'', ''31-60'', ''61-90'' or ''90+'' days past due.';
COMMENT ON COLUMN trial_bank_views.contacts.overdue_amount IS 'Overdue debt on that day, in AZN.';
COMMENT ON COLUMN trial_bank_views.contacts.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.contacts.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.contacts.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.contacts.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';

-- promises -------------------------------------------------------------------
CREATE VIEW trial_bank_views.promises AS
SELECT r.promise_id,
       r.contact_id,
       r.loan_id,
       t.contacted_at::date AS promised_on,
       k.code AS collector_code,
       k.team,
       k.hired_on AS collector_hired_on,
       t.channel AS contact_channel,
       r.due_on,
       r.amount,
       r.status,
       r.paid_on,
       t.days_past_due,
       CASE WHEN t.days_past_due = 0 THEN 'current' WHEN t.days_past_due <= 30 THEN '1-30' WHEN t.days_past_due <= 60 THEN '31-60' WHEN t.days_past_due <= 90 THEN '61-90' ELSE '90+' END AS overdue_bucket,
       l.product,
       l.sales_channel,
       b.name AS branch,
       b.region
FROM trial_bank.promises r
JOIN trial_bank.contacts t ON t.contact_id = r.contact_id
JOIN trial_bank.collectors k ON k.collector_id = t.collector_id
JOIN trial_bank.loans l ON l.loan_id = r.loan_id
JOIN trial_bank.branches b ON b.branch_id = l.branch_id;

COMMENT ON VIEW trial_bank_views.promises IS 'Promises to pay that customers gave to a collector. One row per promise.';
COMMENT ON COLUMN trial_bank_views.promises.promise_id IS 'Promise key.';
COMMENT ON COLUMN trial_bank_views.promises.contact_id IS 'The contact in which it was given.';
COMMENT ON COLUMN trial_bank_views.promises.loan_id IS 'Loan key.';
COMMENT ON COLUMN trial_bank_views.promises.promised_on IS 'Date the customer gave the promise.';
COMMENT ON COLUMN trial_bank_views.promises.collector_code IS 'Employee who made the contact, by code (no names).';
COMMENT ON COLUMN trial_bank_views.promises.team IS 'Collection team: ''early'' (1-30 days past due), ''late'' (31-90) or ''legal'' (over 90).';
COMMENT ON COLUMN trial_bank_views.promises.collector_hired_on IS 'Date that employee started.';
COMMENT ON COLUMN trial_bank_views.promises.contact_channel IS '''call'' or ''visit''.';
COMMENT ON COLUMN trial_bank_views.promises.due_on IS 'Date until which the customer promised to pay.';
COMMENT ON COLUMN trial_bank_views.promises.amount IS 'Promised amount, in AZN.';
COMMENT ON COLUMN trial_bank_views.promises.status IS '''kept'' (paid in time), ''broken'' or ''open'' (the date is still to come).';
COMMENT ON COLUMN trial_bank_views.promises.paid_on IS 'Date of the payment that kept it.';
COMMENT ON COLUMN trial_bank_views.promises.days_past_due IS 'Days past due when it was given.';
COMMENT ON COLUMN trial_bank_views.promises.overdue_bucket IS '''1-30'', ''31-60'', ''61-90'' or ''90+'' days past due when it was given.';
COMMENT ON COLUMN trial_bank_views.promises.product IS 'Loan product: ''cash_loan'', ''car_loan'', ''mortgage'' or ''micro_business''.';
COMMENT ON COLUMN trial_bank_views.promises.sales_channel IS 'Where the loan was sold: ''branch'', ''mobile_app'' or ''partner'' (a shop that offers the bank''s cash loans).';
COMMENT ON COLUMN trial_bank_views.promises.branch IS 'Branch that manages the loan.';
COMMENT ON COLUMN trial_bank_views.promises.region IS 'Region of that branch: ''Baku'', ''Absheron'', ''West'', ''South'' or ''North''.';

-- collectors -----------------------------------------------------------------
CREATE VIEW trial_bank_views.collectors AS
SELECT k.code AS collector_code,
       k.team,
       k.hired_on,
       k.left_on
FROM trial_bank.collectors k;

COMMENT ON VIEW trial_bank_views.collectors IS 'Employees of the collection teams, by code. One row per employee.';
COMMENT ON COLUMN trial_bank_views.collectors.collector_code IS 'Code of the employee.';
COMMENT ON COLUMN trial_bank_views.collectors.team IS 'Collection team: ''early'' (1-30 days past due), ''late'' (31-90) or ''legal'' (over 90).';
COMMENT ON COLUMN trial_bank_views.collectors.hired_on IS 'Date the employee started.';
COMMENT ON COLUMN trial_bank_views.collectors.left_on IS 'Last day at work. NULL: still working.';

-- access ---------------------------------------------------------------------
GRANT USAGE ON SCHEMA trial_bank_views TO analytics_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA trial_bank_views TO analytics_reader;
