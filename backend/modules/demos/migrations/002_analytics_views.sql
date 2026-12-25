-- 002: Approved analytical views.
-- The "analytics" schema is the only place AI agents can read from. Every view
-- and column has a COMMENT: the Data Source Layer (Phase 2) passes these
-- descriptions to the LLM so it knows what each column means.
-- Views run with their owner's privileges, so the read-only role needs SELECT
-- on these views only, never on the raw "olist" tables.

CREATE SCHEMA IF NOT EXISTS analytics;
REVOKE ALL ON SCHEMA analytics FROM PUBLIC;
COMMENT ON SCHEMA analytics IS 'Approved, documented views of the Olist e-commerce data. The only schema AI agents can query.';

-- customers ------------------------------------------------------------------
CREATE VIEW analytics.customers AS
SELECT customer_id,
       customer_unique_id,
       customer_zip_code_prefix AS zip_code_prefix,
       customer_city            AS city,
       customer_state           AS state
FROM olist.customers;

COMMENT ON VIEW analytics.customers IS 'Customers. One row per customer_id; a person who ordered several times has several customer_id values but one customer_unique_id.';
COMMENT ON COLUMN analytics.customers.customer_id IS 'Customer key used in orders. Unique per order, not per person.';
COMMENT ON COLUMN analytics.customers.customer_unique_id IS 'Identifies the real person across orders. Use it to count distinct or repeat customers.';
COMMENT ON COLUMN analytics.customers.zip_code_prefix IS 'First 5 digits of the Brazilian zip code.';
COMMENT ON COLUMN analytics.customers.city IS 'Customer city (lowercase, Portuguese).';
COMMENT ON COLUMN analytics.customers.state IS 'Two-letter Brazilian state code, e.g. SP, RJ, MG.';

-- sellers --------------------------------------------------------------------
CREATE VIEW analytics.sellers AS
SELECT seller_id,
       seller_zip_code_prefix AS zip_code_prefix,
       seller_city            AS city,
       seller_state           AS state
FROM olist.sellers;

COMMENT ON VIEW analytics.sellers IS 'Marketplace sellers. One row per seller.';
COMMENT ON COLUMN analytics.sellers.seller_id IS 'Seller key.';
COMMENT ON COLUMN analytics.sellers.zip_code_prefix IS 'First 5 digits of the Brazilian zip code.';
COMMENT ON COLUMN analytics.sellers.city IS 'Seller city (lowercase, Portuguese).';
COMMENT ON COLUMN analytics.sellers.state IS 'Two-letter Brazilian state code.';

-- products -------------------------------------------------------------------
CREATE VIEW analytics.products AS
SELECT p.product_id,
       p.product_category_name AS category_name_pt,
       COALESCE(t.product_category_name_english, p.product_category_name, 'unknown') AS category,
       p.product_name_lenght        AS name_length,
       p.product_description_lenght AS description_length,
       p.product_photos_qty         AS photos_qty,
       p.product_weight_g           AS weight_g,
       p.product_length_cm          AS length_cm,
       p.product_height_cm          AS height_cm,
       p.product_width_cm           AS width_cm
FROM olist.products p
LEFT JOIN olist.product_category_name_translation t
       ON t.product_category_name = p.product_category_name;

COMMENT ON VIEW analytics.products IS 'Products with the category translated to English. One row per product.';
COMMENT ON COLUMN analytics.products.product_id IS 'Product key.';
COMMENT ON COLUMN analytics.products.category_name_pt IS 'Original Portuguese category name; NULL when unknown.';
COMMENT ON COLUMN analytics.products.category IS 'English category name. Falls back to the Portuguese name when no translation exists, and to ''unknown'' when the category is missing.';
COMMENT ON COLUMN analytics.products.name_length IS 'Number of characters in the product name.';
COMMENT ON COLUMN analytics.products.description_length IS 'Number of characters in the product description.';
COMMENT ON COLUMN analytics.products.photos_qty IS 'Number of published product photos.';
COMMENT ON COLUMN analytics.products.weight_g IS 'Product weight in grams.';
COMMENT ON COLUMN analytics.products.length_cm IS 'Product length in centimeters.';
COMMENT ON COLUMN analytics.products.height_cm IS 'Product height in centimeters.';
COMMENT ON COLUMN analytics.products.width_cm IS 'Product width in centimeters.';

-- orders ---------------------------------------------------------------------
CREATE VIEW analytics.orders AS
SELECT order_id,
       customer_id,
       order_status,
       order_purchase_timestamp,
       order_approved_at,
       order_delivered_carrier_date,
       order_delivered_customer_date,
       order_estimated_delivery_date
FROM olist.orders;

COMMENT ON VIEW analytics.orders IS 'Orders, one row per order. Timestamps are Brazil local time. Data covers September 2016 to October 2018; months at both ends are incomplete. For delivery analysis prefer analytics.order_delivery.';
COMMENT ON COLUMN analytics.orders.order_id IS 'Order key.';
COMMENT ON COLUMN analytics.orders.customer_id IS 'Key to analytics.customers.';
COMMENT ON COLUMN analytics.orders.order_status IS 'One of: delivered, shipped, canceled, unavailable, invoiced, processing, created, approved.';
COMMENT ON COLUMN analytics.orders.order_purchase_timestamp IS 'When the customer placed the order.';
COMMENT ON COLUMN analytics.orders.order_approved_at IS 'When the payment was approved.';
COMMENT ON COLUMN analytics.orders.order_delivered_carrier_date IS 'When the seller handed the order to the logistics carrier.';
COMMENT ON COLUMN analytics.orders.order_delivered_customer_date IS 'When the customer received the order. NULL if not delivered.';
COMMENT ON COLUMN analytics.orders.order_estimated_delivery_date IS 'Delivery date promised to the customer at purchase time (date at midnight).';

-- order_items ----------------------------------------------------------------
CREATE VIEW analytics.order_items AS
SELECT order_id,
       order_item_id,
       product_id,
       seller_id,
       shipping_limit_date,
       price,
       freight_value
FROM olist.order_items;

COMMENT ON VIEW analytics.order_items IS 'Items in each order. One row per item; an order with 3 units has 3 rows (order_item_id 1, 2, 3). Order revenue = SUM(price), shipping cost = SUM(freight_value).';
COMMENT ON COLUMN analytics.order_items.order_id IS 'Key to analytics.orders.';
COMMENT ON COLUMN analytics.order_items.order_item_id IS 'Sequence number of the item within the order, starting at 1.';
COMMENT ON COLUMN analytics.order_items.product_id IS 'Key to analytics.products.';
COMMENT ON COLUMN analytics.order_items.seller_id IS 'Key to analytics.sellers.';
COMMENT ON COLUMN analytics.order_items.shipping_limit_date IS 'Deadline for the seller to hand the item to the carrier.';
COMMENT ON COLUMN analytics.order_items.price IS 'Item price in Brazilian reais (BRL).';
COMMENT ON COLUMN analytics.order_items.freight_value IS 'Freight cost of the item in BRL. Split across items when the order has several.';

-- order_payments -------------------------------------------------------------
CREATE VIEW analytics.order_payments AS
SELECT order_id,
       payment_sequential,
       payment_type,
       payment_installments,
       payment_value
FROM olist.order_payments;

COMMENT ON VIEW analytics.order_payments IS 'Payments. An order can be paid with several payment methods, one row each.';
COMMENT ON COLUMN analytics.order_payments.order_id IS 'Key to analytics.orders.';
COMMENT ON COLUMN analytics.order_payments.payment_sequential IS 'Sequence number of the payment within the order.';
COMMENT ON COLUMN analytics.order_payments.payment_type IS 'credit_card, boleto, voucher, debit_card or not_defined.';
COMMENT ON COLUMN analytics.order_payments.payment_installments IS 'Number of installments chosen by the customer.';
COMMENT ON COLUMN analytics.order_payments.payment_value IS 'Amount paid in BRL.';

-- order_reviews --------------------------------------------------------------
CREATE VIEW analytics.order_reviews AS
SELECT review_id,
       order_id,
       review_score,
       review_comment_title,
       review_comment_message,
       review_creation_date,
       review_answer_timestamp
FROM olist.order_reviews;

COMMENT ON VIEW analytics.order_reviews IS 'Customer satisfaction reviews. A few orders have more than one review, and one review can cover several orders.';
COMMENT ON COLUMN analytics.order_reviews.review_id IS 'Review key (unique together with order_id).';
COMMENT ON COLUMN analytics.order_reviews.order_id IS 'Key to analytics.orders.';
COMMENT ON COLUMN analytics.order_reviews.review_score IS 'Satisfaction score from 1 (worst) to 5 (best).';
COMMENT ON COLUMN analytics.order_reviews.review_comment_title IS 'Optional comment title, in Portuguese.';
COMMENT ON COLUMN analytics.order_reviews.review_comment_message IS 'Optional comment text, in Portuguese.';
COMMENT ON COLUMN analytics.order_reviews.review_creation_date IS 'When the satisfaction survey was sent to the customer.';
COMMENT ON COLUMN analytics.order_reviews.review_answer_timestamp IS 'When the customer answered the survey.';

-- geolocation ----------------------------------------------------------------
CREATE VIEW analytics.zip_code_locations AS
SELECT geolocation_zip_code_prefix              AS zip_code_prefix,
       round(avg(geolocation_lat)::numeric, 6)  AS latitude,
       round(avg(geolocation_lng)::numeric, 6)  AS longitude,
       mode() WITHIN GROUP (ORDER BY geolocation_city) AS city,
       mode() WITHIN GROUP (ORDER BY geolocation_state) AS state
FROM olist.geolocation
GROUP BY geolocation_zip_code_prefix;

COMMENT ON VIEW analytics.zip_code_locations IS 'Approximate location of each zip code prefix (average of the raw coordinates). One row per zip_code_prefix; join on customers.zip_code_prefix or sellers.zip_code_prefix. Some zip codes are missing.';
COMMENT ON COLUMN analytics.zip_code_locations.zip_code_prefix IS 'First 5 digits of the Brazilian zip code.';
COMMENT ON COLUMN analytics.zip_code_locations.latitude IS 'Average latitude.';
COMMENT ON COLUMN analytics.zip_code_locations.longitude IS 'Average longitude.';
COMMENT ON COLUMN analytics.zip_code_locations.city IS 'Most frequent city name for the zip code prefix.';
COMMENT ON COLUMN analytics.zip_code_locations.state IS 'Most frequent state code for the zip code prefix.';

-- order_delivery (enriched) --------------------------------------------------
CREATE VIEW analytics.order_delivery AS
SELECT o.order_id,
       o.customer_id,
       c.customer_unique_id,
       c.customer_state,
       c.customer_city,
       o.order_status,
       o.order_purchase_timestamp,
       date_trunc('month', o.order_purchase_timestamp)::date AS purchase_month,
       o.order_delivered_carrier_date,
       o.order_delivered_customer_date,
       o.order_estimated_delivery_date,
       round((extract(epoch FROM o.order_delivered_customer_date - o.order_purchase_timestamp) / 86400)::numeric, 2)
           AS delivery_days,
       round((extract(epoch FROM o.order_estimated_delivery_date - o.order_purchase_timestamp) / 86400)::numeric, 2)
           AS estimated_delivery_days,
       round((extract(epoch FROM o.order_delivered_carrier_date - o.order_purchase_timestamp) / 86400)::numeric, 2)
           AS seller_handling_days,
       round((extract(epoch FROM o.order_delivered_customer_date - o.order_delivered_carrier_date) / 86400)::numeric, 2)
           AS carrier_transit_days,
       o.order_delivered_customer_date::date - o.order_estimated_delivery_date::date AS delay_days,
       o.order_delivered_customer_date::date > o.order_estimated_delivery_date::date AS is_late
FROM olist.orders o
JOIN olist.customers c ON c.customer_id = o.customer_id;

COMMENT ON VIEW analytics.order_delivery IS 'One row per order with delivery performance metrics and customer location. Metrics are NULL when the order was not delivered (filter order_status = ''delivered'' and order_delivered_customer_date IS NOT NULL for delivery analysis). Group by purchase_month for trends.';
COMMENT ON COLUMN analytics.order_delivery.order_id IS 'Key to analytics.orders.';
COMMENT ON COLUMN analytics.order_delivery.customer_id IS 'Key to analytics.customers.';
COMMENT ON COLUMN analytics.order_delivery.customer_unique_id IS 'Identifies the real person across orders.';
COMMENT ON COLUMN analytics.order_delivery.customer_state IS 'Customer state code, e.g. SP.';
COMMENT ON COLUMN analytics.order_delivery.customer_city IS 'Customer city.';
COMMENT ON COLUMN analytics.order_delivery.order_status IS 'Order status, e.g. delivered, shipped, canceled.';
COMMENT ON COLUMN analytics.order_delivery.order_purchase_timestamp IS 'When the order was placed.';
COMMENT ON COLUMN analytics.order_delivery.purchase_month IS 'First day of the purchase month. Use for monthly trends.';
COMMENT ON COLUMN analytics.order_delivery.order_delivered_carrier_date IS 'When the seller handed the order to the carrier.';
COMMENT ON COLUMN analytics.order_delivery.order_delivered_customer_date IS 'When the customer received the order.';
COMMENT ON COLUMN analytics.order_delivery.order_estimated_delivery_date IS 'Delivery date promised at purchase time.';
COMMENT ON COLUMN analytics.order_delivery.delivery_days IS 'Days from purchase to delivery to the customer (decimal).';
COMMENT ON COLUMN analytics.order_delivery.estimated_delivery_days IS 'Days from purchase to the promised delivery date (decimal).';
COMMENT ON COLUMN analytics.order_delivery.seller_handling_days IS 'Days from purchase until the seller handed the order to the carrier.';
COMMENT ON COLUMN analytics.order_delivery.carrier_transit_days IS 'Days the carrier needed from handoff to delivery.';
COMMENT ON COLUMN analytics.order_delivery.delay_days IS 'Delivery date minus promised date, in whole days. Positive = late, zero or negative = on time.';
COMMENT ON COLUMN analytics.order_delivery.is_late IS 'TRUE when delivered after the promised date. NULL when not delivered.';
