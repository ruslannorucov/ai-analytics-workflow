-- 031: Two columns with personal data in the fictional bank, to show how they are hidden.
--
-- A real bank leaves such columns out of the views it gives the platform. Here one view keeps
-- them, and datasets/bank.toml marks them as personal: no query, model, screen or export gets them.
-- Everything is invented: the names are numbers, and no phone number starts with 00.

CREATE OR REPLACE VIEW trial_bank_views.customers AS
SELECT c.customer_id,
       c.segment,
       CASE WHEN 2026 - c.birth_year < 30 THEN 'under 30' WHEN 2026 - c.birth_year < 45 THEN '30-44' WHEN 2026 - c.birth_year < 60 THEN '45-59' ELSE '60+' END AS age_band,
       c.region,
       c.income_band,
       c.customer_since,
       'Test Customer ' || c.customer_id AS full_name,
       '+994 00 ' || to_char(c.customer_id % 10000000, 'FM000-00-00') AS phone
FROM trial_bank.customers c;

COMMENT ON VIEW trial_bank_views.customers IS 'Customers with a loan. One row per customer.';
COMMENT ON COLUMN trial_bank_views.customers.full_name IS 'Name (invented). Personal data.';
COMMENT ON COLUMN trial_bank_views.customers.phone IS 'Phone number (invented). Personal data.';
