-- 008: Approved analytical views of the restaurant demo (M1).
-- Same pattern as "analytics" for Olist: the agents read only these views, and
-- every view and column carries a COMMENT that the Data Source Layer passes to
-- the LLM as documentation. Business rules (what counts as sales, food cost,
-- day parts) are defined here once, so every question uses the same definitions.
--
-- Definitions used below:
--   line sales   = quantity * unit_price of a line that is not voided
--   gross sales  = sum of line sales of an order
--   net sales    = gross sales - discount (service charge and tips are not sales)
--   food cost    = quantity * unit_cost at the order date (menu_price_history)
--   sales totals count completed orders only; cancelled and refunded orders are excluded

CREATE SCHEMA IF NOT EXISTS restaurant_analytics;
REVOKE ALL ON SCHEMA restaurant_analytics FROM PUBLIC;
COMMENT ON SCHEMA restaurant_analytics IS 'Approved, documented views of the restaurant demo (a fictional group of three restaurants in Baku, synthetic data). The only restaurant schema AI agents can query.';

-- branches -------------------------------------------------------------------
CREATE VIEW restaurant_analytics.branches AS
SELECT b.branch_id,
       b.name AS branch,
       b.district,
       b.opened_on,
       b.seats,
       b.has_terrace,
       (SELECT count(*) FROM restaurant.dining_tables t WHERE t.branch_id = b.branch_id) AS table_count
FROM restaurant.branches b;

COMMENT ON VIEW restaurant_analytics.branches IS 'Restaurant branches. One row per branch.';
COMMENT ON COLUMN restaurant_analytics.branches.branch_id IS 'Branch key.';
COMMENT ON COLUMN restaurant_analytics.branches.branch IS 'Branch name, used in every other view (''Sabail'', ''Yasamal'' or ''Khatai'').';
COMMENT ON COLUMN restaurant_analytics.branches.district IS 'District of Baku where the branch is.';
COMMENT ON COLUMN restaurant_analytics.branches.opened_on IS 'Date the branch opened.';
COMMENT ON COLUMN restaurant_analytics.branches.seats IS 'Number of seats (hall and terrace).';
COMMENT ON COLUMN restaurant_analytics.branches.has_terrace IS 'True when the branch has a summer terrace.';
COMMENT ON COLUMN restaurant_analytics.branches.table_count IS 'Number of dining tables.';

-- menu_items -----------------------------------------------------------------
CREATE VIEW restaurant_analytics.menu_items AS
SELECT m.item_id,
       m.name AS item_name,
       c.name AS category,
       c.course,
       m.launched_on,
       m.is_active,
       p.price     AS current_price,
       p.unit_cost AS current_unit_cost,
       round(100 * p.unit_cost / p.price, 1) AS current_food_cost_pct
FROM restaurant.menu_items m
JOIN restaurant.menu_categories c ON c.category_id = m.category_id
JOIN restaurant.menu_price_history p ON p.item_id = m.item_id AND p.valid_to IS NULL;

COMMENT ON VIEW restaurant_analytics.menu_items IS 'Menu items with their current price and food cost. One row per item. Past prices and costs are in menu_price_history.';
COMMENT ON COLUMN restaurant_analytics.menu_items.item_id IS 'Menu item key.';
COMMENT ON COLUMN restaurant_analytics.menu_items.item_name IS 'Item name in English, e.g. ''Lamb lula kebab''.';
COMMENT ON COLUMN restaurant_analytics.menu_items.category IS 'Menu category, e.g. Kebabs, Soups, Salads, Desserts, Hot drinks, Cold drinks.';
COMMENT ON COLUMN restaurant_analytics.menu_items.course IS '''food'' or ''drink''.';
COMMENT ON COLUMN restaurant_analytics.menu_items.launched_on IS 'Date the item was added to the menu.';
COMMENT ON COLUMN restaurant_analytics.menu_items.is_active IS 'True when the item is on the menu today.';
COMMENT ON COLUMN restaurant_analytics.menu_items.current_price IS 'Current menu price in AZN.';
COMMENT ON COLUMN restaurant_analytics.menu_items.current_unit_cost IS 'Current ingredient cost of one portion in AZN. NULL when the recipe is not costed yet.';
COMMENT ON COLUMN restaurant_analytics.menu_items.current_food_cost_pct IS 'current_unit_cost / current_price * 100.';

-- menu_price_history ---------------------------------------------------------
CREATE VIEW restaurant_analytics.menu_price_history AS
SELECT p.item_id,
       m.name AS item_name,
       c.name AS category,
       p.valid_from,
       p.valid_to,
       p.price,
       p.unit_cost
FROM restaurant.menu_price_history p
JOIN restaurant.menu_items m ON m.item_id = p.item_id
JOIN restaurant.menu_categories c ON c.category_id = m.category_id;

COMMENT ON VIEW restaurant_analytics.menu_price_history IS 'Price and food cost of each menu item over time. One row per item and period.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.item_id IS 'Menu item key.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.item_name IS 'Item name.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.category IS 'Menu category.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.valid_from IS 'First day this price and cost applied.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.valid_to IS 'First day the next price applied (exclusive). NULL for the current row.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.price IS 'Menu price in AZN.';
COMMENT ON COLUMN restaurant_analytics.menu_price_history.unit_cost IS 'Ingredient cost of one portion in AZN. NULL when not costed.';

-- order_lines ----------------------------------------------------------------
CREATE VIEW restaurant_analytics.order_lines AS
SELECT oi.order_id,
       oi.line_no,
       o.opened_at::date AS order_date,
       b.name AS branch,
       o.channel,
       o.status AS order_status,
       oi.item_id,
       m.name AS item_name,
       c.name AS category,
       c.course,
       oi.quantity,
       oi.unit_price,
       CASE WHEN oi.voided THEN 0 ELSE oi.quantity * oi.unit_price END AS line_sales,
       p.unit_cost,
       CASE WHEN oi.voided THEN 0 ELSE oi.quantity * p.unit_cost END AS line_food_cost,
       oi.voided,
       oi.void_reason
FROM restaurant.order_items oi
JOIN restaurant.orders o ON o.order_id = oi.order_id
JOIN restaurant.branches b ON b.branch_id = o.branch_id
JOIN restaurant.menu_items m ON m.item_id = oi.item_id
JOIN restaurant.menu_categories c ON c.category_id = m.category_id
LEFT JOIN restaurant.menu_price_history p
       ON p.item_id = oi.item_id
      AND o.opened_at::date >= p.valid_from
      AND (p.valid_to IS NULL OR o.opened_at::date < p.valid_to);

COMMENT ON VIEW restaurant_analytics.order_lines IS 'Lines of every check: what was sold, at what price and food cost. One row per order line. For sales totals filter order_status = ''completed''.';
COMMENT ON COLUMN restaurant_analytics.order_lines.order_id IS 'Check (order) key.';
COMMENT ON COLUMN restaurant_analytics.order_lines.line_no IS 'Line number within the check.';
COMMENT ON COLUMN restaurant_analytics.order_lines.order_date IS 'Date the check was opened (Baku local time).';
COMMENT ON COLUMN restaurant_analytics.order_lines.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.order_lines.channel IS '''dine_in'', ''takeaway'' or ''delivery''.';
COMMENT ON COLUMN restaurant_analytics.order_lines.order_status IS 'Status of the check: ''completed'', ''cancelled'' or ''refunded''. Only completed checks count as sales.';
COMMENT ON COLUMN restaurant_analytics.order_lines.item_id IS 'Menu item key.';
COMMENT ON COLUMN restaurant_analytics.order_lines.item_name IS 'Menu item name.';
COMMENT ON COLUMN restaurant_analytics.order_lines.category IS 'Menu category.';
COMMENT ON COLUMN restaurant_analytics.order_lines.course IS '''food'' or ''drink''.';
COMMENT ON COLUMN restaurant_analytics.order_lines.quantity IS 'Portions sold. A negative quantity is a return that the POS did not mark as a void (a data quality issue).';
COMMENT ON COLUMN restaurant_analytics.order_lines.unit_price IS 'Price of one portion on the check, in AZN.';
COMMENT ON COLUMN restaurant_analytics.order_lines.line_sales IS 'quantity * unit_price in AZN; 0 for voided lines. Before the order-level discount.';
COMMENT ON COLUMN restaurant_analytics.order_lines.unit_cost IS 'Ingredient cost of one portion on the order date, in AZN. NULL when the recipe is not costed.';
COMMENT ON COLUMN restaurant_analytics.order_lines.line_food_cost IS 'quantity * unit_cost in AZN; 0 for voided lines; NULL when not costed.';
COMMENT ON COLUMN restaurant_analytics.order_lines.voided IS 'True when the line was removed from the check (not sold).';
COMMENT ON COLUMN restaurant_analytics.order_lines.void_reason IS 'Why the line was voided, e.g. ''kitchen_error'', ''guest_changed_mind''.';

-- orders ---------------------------------------------------------------------
CREATE VIEW restaurant_analytics.orders AS
WITH lines AS (
    SELECT order_id,
           sum(quantity) FILTER (WHERE NOT voided) AS items_count,
           sum(line_sales) AS gross_sales,
           sum(line_food_cost) AS food_cost,
           count(*) FILTER (WHERE voided) AS voided_lines
    FROM restaurant_analytics.order_lines
    GROUP BY order_id
), paid AS (
    SELECT order_id, sum(amount) AS paid_amount, sum(tip) AS tip_amount
    FROM restaurant.payments
    GROUP BY order_id
)
SELECT o.order_id,
       b.name AS branch,
       o.channel,
       o.status,
       o.opened_at::date AS order_date,
       o.opened_at,
       o.closed_at,
       extract(hour FROM o.opened_at)::int AS hour_of_day,
       trim(to_char(o.opened_at, 'Day')) AS weekday,
       extract(isodow FROM o.opened_at) >= 6 AS is_weekend,
       CASE
           WHEN extract(hour FROM o.opened_at) < 16 THEN 'lunch'
           WHEN extract(hour FROM o.opened_at) < 18 THEN 'afternoon'
           ELSE 'dinner'
       END AS daypart,
       round(extract(epoch FROM o.closed_at - o.opened_at) / 60)::int AS duration_minutes,
       o.guests,
       t.area AS table_area,
       s.staff_code AS waiter_code,
       o.customer_id IS NOT NULL AS is_loyalty_member,
       o.customer_id,
       coalesce(l.items_count, 0) AS items_count,
       coalesce(l.gross_sales, 0) AS gross_sales,
       o.discount_amount,
       o.discount_reason,
       coalesce(l.gross_sales, 0) - o.discount_amount AS net_sales,
       o.service_charge,
       l.food_cost,
       coalesce(l.voided_lines, 0) AS voided_lines,
       coalesce(p.paid_amount, 0) AS paid_amount,
       coalesce(p.tip_amount, 0) AS tip_amount
FROM restaurant.orders o
JOIN restaurant.branches b ON b.branch_id = o.branch_id
LEFT JOIN restaurant.dining_tables t ON t.table_id = o.table_id
LEFT JOIN restaurant.staff s ON s.staff_id = o.waiter_id
LEFT JOIN lines l ON l.order_id = o.order_id
LEFT JOIN paid p ON p.order_id = o.order_id;

COMMENT ON VIEW restaurant_analytics.orders IS 'Checks (orders) with their totals. One row per check. Sales metrics must use status = ''completed''. Data starts 2025-12-01; check max(order_date) for the latest day.';
COMMENT ON COLUMN restaurant_analytics.orders.order_id IS 'Check key.';
COMMENT ON COLUMN restaurant_analytics.orders.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.orders.channel IS '''dine_in'' (in the hall or on the terrace), ''takeaway'' or ''delivery''.';
COMMENT ON COLUMN restaurant_analytics.orders.status IS '''completed'', ''cancelled'' (not paid) or ''refunded'' (paid, then refunded). Only completed checks count as sales.';
COMMENT ON COLUMN restaurant_analytics.orders.order_date IS 'Date the check was opened (Baku local time).';
COMMENT ON COLUMN restaurant_analytics.orders.opened_at IS 'When the check was opened (guests seated or order placed).';
COMMENT ON COLUMN restaurant_analytics.orders.closed_at IS 'When the check was closed (paid). NULL means the POS did not record the closing (a data quality issue).';
COMMENT ON COLUMN restaurant_analytics.orders.hour_of_day IS 'Hour the check was opened, 0-23.';
COMMENT ON COLUMN restaurant_analytics.orders.weekday IS 'Weekday name in English, e.g. ''Friday''.';
COMMENT ON COLUMN restaurant_analytics.orders.is_weekend IS 'True on Saturday and Sunday.';
COMMENT ON COLUMN restaurant_analytics.orders.daypart IS '''lunch'' (opened before 16:00), ''afternoon'' (16:00-17:59) or ''dinner'' (from 18:00).';
COMMENT ON COLUMN restaurant_analytics.orders.duration_minutes IS 'Minutes from opening to closing the check. For dine_in this is how long the table was occupied. NULL when closed_at is missing.';
COMMENT ON COLUMN restaurant_analytics.orders.guests IS 'Number of guests (covers) on the check. 1 for takeaway and delivery.';
COMMENT ON COLUMN restaurant_analytics.orders.table_area IS '''hall'' or ''terrace'' for dine_in; NULL otherwise.';
COMMENT ON COLUMN restaurant_analytics.orders.waiter_code IS 'Code of the waiter who served the table (no names); NULL for takeaway and delivery.';
COMMENT ON COLUMN restaurant_analytics.orders.is_loyalty_member IS 'True when a loyalty member was identified on the check.';
COMMENT ON COLUMN restaurant_analytics.orders.customer_id IS 'Loyalty member key; NULL for guests outside the programme.';
COMMENT ON COLUMN restaurant_analytics.orders.items_count IS 'Portions sold on the check (voided lines excluded).';
COMMENT ON COLUMN restaurant_analytics.orders.gross_sales IS 'Sum of line sales in AZN, before the discount.';
COMMENT ON COLUMN restaurant_analytics.orders.discount_amount IS 'Discount given on the check in AZN.';
COMMENT ON COLUMN restaurant_analytics.orders.discount_reason IS '''loyalty'', ''promo'' or ''manager''; NULL without a discount.';
COMMENT ON COLUMN restaurant_analytics.orders.net_sales IS 'gross_sales - discount_amount in AZN. This is the revenue of the check. Excludes service charge and tips.';
COMMENT ON COLUMN restaurant_analytics.orders.service_charge IS 'Service charge in AZN (10% of net sales for dine_in). Not revenue.';
COMMENT ON COLUMN restaurant_analytics.orders.food_cost IS 'Ingredient cost of the items sold in AZN. NULL when an item on the check is not costed.';
COMMENT ON COLUMN restaurant_analytics.orders.voided_lines IS 'Number of lines removed from the check.';
COMMENT ON COLUMN restaurant_analytics.orders.paid_amount IS 'Sum of payments recorded for the check in AZN (tips excluded).';
COMMENT ON COLUMN restaurant_analytics.orders.tip_amount IS 'Tips paid with the check in AZN.';

-- daily_branch_sales ---------------------------------------------------------
CREATE VIEW restaurant_analytics.daily_branch_sales AS
SELECT order_date AS sales_date,
       branch,
       trim(to_char(order_date, 'Day')) AS weekday,
       count(*) FILTER (WHERE status = 'completed') AS orders,
       sum(guests) FILTER (WHERE status = 'completed' AND channel = 'dine_in') AS dine_in_guests,
       sum(net_sales) FILTER (WHERE status = 'completed') AS net_sales,
       round(avg(net_sales) FILTER (WHERE status = 'completed'), 2) AS avg_check,
       sum(net_sales) FILTER (WHERE status = 'completed' AND channel = 'dine_in') AS dine_in_sales,
       sum(net_sales) FILTER (WHERE status = 'completed' AND channel = 'takeaway') AS takeaway_sales,
       sum(net_sales) FILTER (WHERE status = 'completed' AND channel = 'delivery') AS delivery_sales,
       sum(food_cost) FILTER (WHERE status = 'completed') AS food_cost,
       round(100 * sum(food_cost) FILTER (WHERE status = 'completed')
             / nullif(sum(net_sales) FILTER (WHERE status = 'completed'), 0), 1) AS food_cost_pct,
       count(*) FILTER (WHERE status = 'cancelled') AS cancelled_orders,
       sum(discount_amount) FILTER (WHERE status = 'completed') AS discounts
FROM restaurant_analytics.orders
GROUP BY order_date, branch;

COMMENT ON VIEW restaurant_analytics.daily_branch_sales IS 'Daily sales per branch from completed checks. One row per day and branch that had at least one check. A missing day means no checks were recorded (closed or a POS outage).';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.sales_date IS 'Business day.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.weekday IS 'Weekday name in English.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.orders IS 'Completed checks.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.dine_in_guests IS 'Guests (covers) on completed dine_in checks.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.net_sales IS 'Revenue in AZN: net sales of completed checks.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.avg_check IS 'Average net sales per completed check in AZN.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.dine_in_sales IS 'Net sales of dine_in checks in AZN.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.takeaway_sales IS 'Net sales of takeaway checks in AZN.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.delivery_sales IS 'Net sales of delivery checks in AZN.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.food_cost IS 'Ingredient cost of completed checks in AZN (uncosted items count as 0 here).';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.food_cost_pct IS 'food_cost / net_sales * 100.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.cancelled_orders IS 'Cancelled checks.';
COMMENT ON COLUMN restaurant_analytics.daily_branch_sales.discounts IS 'Discounts given on completed checks in AZN.';

-- payments -------------------------------------------------------------------
CREATE VIEW restaurant_analytics.payments AS
SELECT p.payment_id,
       p.order_id,
       b.name AS branch,
       p.method,
       p.amount,
       p.tip,
       p.paid_at,
       p.paid_at::date AS payment_date
FROM restaurant.payments p
JOIN restaurant.orders o ON o.order_id = p.order_id
JOIN restaurant.branches b ON b.branch_id = o.branch_id;

COMMENT ON VIEW restaurant_analytics.payments IS 'Payments of checks. One row per payment; a check can have several (split bills).';
COMMENT ON COLUMN restaurant_analytics.payments.payment_id IS 'Payment key.';
COMMENT ON COLUMN restaurant_analytics.payments.order_id IS 'Check key.';
COMMENT ON COLUMN restaurant_analytics.payments.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.payments.method IS '''cash'', ''card'' or ''online'' (paid in a delivery app).';
COMMENT ON COLUMN restaurant_analytics.payments.amount IS 'Amount paid in AZN, tips excluded.';
COMMENT ON COLUMN restaurant_analytics.payments.tip IS 'Tip in AZN.';
COMMENT ON COLUMN restaurant_analytics.payments.paid_at IS 'Time of payment.';
COMMENT ON COLUMN restaurant_analytics.payments.payment_date IS 'Date of payment.';

-- reservations ---------------------------------------------------------------
CREATE VIEW restaurant_analytics.reservations AS
SELECT r.reservation_id,
       b.name AS branch,
       r.created_at,
       r.reserved_for,
       r.reserved_for::date AS reservation_date,
       trim(to_char(r.reserved_for, 'Day')) AS weekday,
       extract(hour FROM r.reserved_for)::int AS hour_of_day,
       r.party_size,
       r.source,
       r.status,
       r.status = 'no_show' AS is_no_show,
       round(extract(epoch FROM r.reserved_for - r.created_at) / 3600)::int AS lead_time_hours,
       r.customer_id IS NOT NULL AS is_loyalty_member
FROM restaurant.reservations r
JOIN restaurant.branches b ON b.branch_id = r.branch_id;

COMMENT ON VIEW restaurant_analytics.reservations IS 'Table reservations. One row per reservation.';
COMMENT ON COLUMN restaurant_analytics.reservations.reservation_id IS 'Reservation key.';
COMMENT ON COLUMN restaurant_analytics.reservations.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.reservations.created_at IS 'When the reservation was made.';
COMMENT ON COLUMN restaurant_analytics.reservations.reserved_for IS 'Date and time the table was booked for.';
COMMENT ON COLUMN restaurant_analytics.reservations.reservation_date IS 'Date the table was booked for.';
COMMENT ON COLUMN restaurant_analytics.reservations.weekday IS 'Weekday name of reservation_date in English.';
COMMENT ON COLUMN restaurant_analytics.reservations.hour_of_day IS 'Booked hour, 0-23.';
COMMENT ON COLUMN restaurant_analytics.reservations.party_size IS 'Number of guests booked.';
COMMENT ON COLUMN restaurant_analytics.reservations.source IS '''phone'', ''website'', ''walk_in'' or ''app''.';
COMMENT ON COLUMN restaurant_analytics.reservations.status IS '''honored'' (guests came), ''no_show'' (did not come, did not cancel) or ''cancelled''.';
COMMENT ON COLUMN restaurant_analytics.reservations.is_no_show IS 'True when the guests did not come and did not cancel.';
COMMENT ON COLUMN restaurant_analytics.reservations.lead_time_hours IS 'Hours between making the reservation and the booked time.';
COMMENT ON COLUMN restaurant_analytics.reservations.is_loyalty_member IS 'True when a loyalty member made the reservation.';

-- staff ----------------------------------------------------------------------
CREATE VIEW restaurant_analytics.staff AS
SELECT s.staff_code,
       b.name AS branch,
       s.role,
       s.hired_on,
       s.left_on,
       s.left_on IS NULL AS is_active,
       s.hourly_wage
FROM restaurant.staff s
JOIN restaurant.branches b ON b.branch_id = s.branch_id;

COMMENT ON VIEW restaurant_analytics.staff IS 'Employees by code (no names). One row per employee, including those who left.';
COMMENT ON COLUMN restaurant_analytics.staff.staff_code IS 'Employee code, e.g. ''KHT-W07'' (branch, role letter, number). Matches orders.waiter_code.';
COMMENT ON COLUMN restaurant_analytics.staff.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.staff.role IS '''manager'', ''waiter'', ''cook'', ''cashier'' or ''courier''.';
COMMENT ON COLUMN restaurant_analytics.staff.hired_on IS 'Hiring date.';
COMMENT ON COLUMN restaurant_analytics.staff.left_on IS 'Last working day; NULL while employed.';
COMMENT ON COLUMN restaurant_analytics.staff.is_active IS 'True while employed.';
COMMENT ON COLUMN restaurant_analytics.staff.hourly_wage IS 'Hourly wage in AZN.';

-- labor_daily ----------------------------------------------------------------
CREATE VIEW restaurant_analytics.labor_daily AS
SELECT sh.shift_date AS work_date,
       b.name AS branch,
       s.role,
       count(DISTINCT sh.staff_id) AS staff_on_shift,
       round(sum(extract(epoch FROM sh.ended_at - sh.started_at) / 3600), 1) AS hours_worked,
       round(sum(extract(epoch FROM sh.ended_at - sh.started_at) / 3600 * s.hourly_wage), 2) AS labor_cost
FROM restaurant.shifts sh
JOIN restaurant.staff s ON s.staff_id = sh.staff_id
JOIN restaurant.branches b ON b.branch_id = sh.branch_id
GROUP BY sh.shift_date, b.name, s.role;

COMMENT ON VIEW restaurant_analytics.labor_daily IS 'Worked hours and labor cost per day, branch and role. Compare with daily_branch_sales for labor cost as a share of sales.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.work_date IS 'Business day.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.branch IS 'Branch name.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.role IS 'Employee role.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.staff_on_shift IS 'Employees who worked that day.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.hours_worked IS 'Hours worked.';
COMMENT ON COLUMN restaurant_analytics.labor_daily.labor_cost IS 'hours worked * hourly wage, in AZN.';

-- customers ------------------------------------------------------------------
CREATE VIEW restaurant_analytics.customers AS
SELECT customer_id,
       joined_on,
       segment,
       CASE
           WHEN birth_year IS NULL THEN 'unknown'
           WHEN 2026 - birth_year < 25 THEN 'under 25'
           WHEN 2026 - birth_year < 35 THEN '25-34'
           WHEN 2026 - birth_year < 50 THEN '35-49'
           ELSE '50+'
       END AS age_band
FROM restaurant.customers;

COMMENT ON VIEW restaurant_analytics.customers IS 'Loyalty programme members (no names or contact details). One row per member.';
COMMENT ON COLUMN restaurant_analytics.customers.customer_id IS 'Member key, matches orders.customer_id.';
COMMENT ON COLUMN restaurant_analytics.customers.joined_on IS 'Date the member joined the programme.';
COMMENT ON COLUMN restaurant_analytics.customers.segment IS '''regular'', ''family'', ''business'' or ''student''.';
COMMENT ON COLUMN restaurant_analytics.customers.age_band IS 'Age band in 2026: ''under 25'', ''25-34'', ''35-49'', ''50+'' or ''unknown''.';

-- access ---------------------------------------------------------------------
-- The read-only role reads these views and nothing in "restaurant" (see 004).
GRANT USAGE ON SCHEMA restaurant_analytics TO analytics_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA restaurant_analytics TO analytics_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA restaurant_analytics GRANT SELECT ON TABLES TO analytics_reader;
