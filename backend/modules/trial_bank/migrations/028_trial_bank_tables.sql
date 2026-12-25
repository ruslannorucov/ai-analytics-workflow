-- 028: Raw tables of the trial bank (package bank-trial).
-- A fictional bank: loans with their repayment schedules, payments, and the work of the teams
-- that collect overdue debt. The structure follows a usual loan data mart. The data is synthetic:
-- modules/trial_bank/scripts/load_bank.py generates it with a fixed seed.
--
-- This is the raw layer: only the admin role reads it. AI agents read the documented views in
-- "trial_bank_views" (migration 029). Timestamps are Baku local time (UTC+4). No names, phone
-- numbers or identity codes: customers and employees are stored by code.

CREATE SCHEMA trial_bank;
REVOKE ALL ON SCHEMA trial_bank FROM PUBLIC;
COMMENT ON SCHEMA trial_bank IS 'Raw data of the trial bank (synthetic). Not visible to AI agents.';

CREATE TABLE trial_bank.branches (
    branch_id smallint PRIMARY KEY,
    name      text NOT NULL UNIQUE,
    region    text NOT NULL,
    opened_on date NOT NULL
);

CREATE TABLE trial_bank.collectors (
    collector_id smallint PRIMARY KEY,
    code         text NOT NULL UNIQUE,
    team         text NOT NULL CHECK (team IN ('early', 'late', 'legal')),
    hired_on     date NOT NULL,
    left_on      date
);

CREATE TABLE trial_bank.customers (
    customer_id    integer  PRIMARY KEY,
    segment        text     NOT NULL CHECK (segment IN ('salaried', 'self_employed', 'pensioner', 'business_owner')),
    birth_year     smallint NOT NULL,
    region         text     NOT NULL,
    income_band    text,
    customer_since date     NOT NULL
);

CREATE TABLE trial_bank.loans (
    loan_id            integer       PRIMARY KEY,
    customer_id        integer       NOT NULL REFERENCES trial_bank.customers (customer_id),
    branch_id          smallint      NOT NULL REFERENCES trial_bank.branches (branch_id),
    product            text          NOT NULL CHECK (product IN ('cash_loan', 'car_loan', 'mortgage', 'micro_business')),
    sales_channel      text          NOT NULL CHECK (sales_channel IN ('branch', 'mobile_app', 'partner')),
    amount             numeric(12,2) NOT NULL CHECK (amount > 0),
    annual_rate        numeric(5,2)  NOT NULL,
    term_months        smallint      NOT NULL,
    disbursed_on       date          NOT NULL,
    due_day            smallint      NOT NULL CHECK (due_day BETWEEN 1 AND 28),
    auto_debit         boolean       NOT NULL,
    closed_on          date,
    written_off_on     date,
    written_off_amount numeric(12,2)
);

CREATE TABLE trial_bank.installments (
    loan_id        integer       NOT NULL REFERENCES trial_bank.loans (loan_id),
    installment_no smallint      NOT NULL,
    due_on         date          NOT NULL,
    principal      numeric(12,2) NOT NULL,
    interest       numeric(12,2) NOT NULL,
    paid_amount    numeric(12,2) NOT NULL,
    paid_on        date,
    PRIMARY KEY (loan_id, installment_no)
);

CREATE TABLE trial_bank.payments (
    payment_id    integer       PRIMARY KEY,
    loan_id       integer       NOT NULL REFERENCES trial_bank.loans (loan_id),
    paid_at       timestamp     NOT NULL,
    amount        numeric(12,2) NOT NULL,
    channel       text          NOT NULL CHECK (channel IN ('auto_debit', 'mobile_app', 'terminal', 'branch')),
    overdue_part  numeric(12,2) NOT NULL,
    days_past_due smallint      NOT NULL
);

CREATE TABLE trial_bank.contacts (
    contact_id     integer       PRIMARY KEY,
    loan_id        integer       NOT NULL REFERENCES trial_bank.loans (loan_id),
    collector_id   smallint      NOT NULL REFERENCES trial_bank.collectors (collector_id),
    contacted_at   timestamp     NOT NULL,
    channel        text          NOT NULL CHECK (channel IN ('sms', 'call', 'visit', 'letter')),
    result         text,
    days_past_due  smallint      NOT NULL,
    overdue_amount numeric(12,2) NOT NULL
);

CREATE TABLE trial_bank.promises (
    promise_id integer       PRIMARY KEY,
    contact_id integer       NOT NULL UNIQUE REFERENCES trial_bank.contacts (contact_id),
    loan_id    integer       NOT NULL REFERENCES trial_bank.loans (loan_id),
    due_on     date          NOT NULL,
    amount     numeric(12,2) NOT NULL,
    status     text          NOT NULL CHECK (status IN ('kept', 'broken', 'open')),
    paid_on    date
);

-- The position of every open loan at the end of each month, and on the newest day.
CREATE TABLE trial_bank.month_ends (
    as_of                 date          NOT NULL,
    loan_id               integer       NOT NULL REFERENCES trial_bank.loans (loan_id),
    outstanding_principal numeric(12,2) NOT NULL,
    overdue_amount        numeric(12,2) NOT NULL,
    days_past_due         smallint      NOT NULL,
    PRIMARY KEY (as_of, loan_id)
);

-- One row: the last day of the data.
CREATE TABLE trial_bank.loaded (
    until date PRIMARY KEY
);

CREATE INDEX ix_payments_loan ON trial_bank.payments (loan_id);
CREATE INDEX ix_payments_paid_at ON trial_bank.payments (paid_at);
CREATE INDEX ix_contacts_loan ON trial_bank.contacts (loan_id);
CREATE INDEX ix_contacts_contacted_at ON trial_bank.contacts (contacted_at);
CREATE INDEX ix_month_ends_loan ON trial_bank.month_ends (loan_id);
