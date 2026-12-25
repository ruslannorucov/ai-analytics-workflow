-- 001: Raw Olist tables.
-- The "olist" schema mirrors the source CSV files one to one (same column names,
-- including the source typos "lenght"). Cleaning and renaming happen in the
-- "analytics" views, never here, so the raw layer can always be reloaded as is.

CREATE SCHEMA IF NOT EXISTS olist;
REVOKE ALL ON SCHEMA olist FROM PUBLIC;
COMMENT ON SCHEMA olist IS 'Raw Olist Brazilian E-Commerce data, loaded from the source CSV files. Not visible to AI agents.';

CREATE TABLE olist.product_category_name_translation (
    product_category_name         text PRIMARY KEY,
    product_category_name_english text NOT NULL
);

CREATE TABLE olist.customers (
    customer_id              text PRIMARY KEY,
    customer_unique_id       text    NOT NULL,
    customer_zip_code_prefix char(5) NOT NULL,
    customer_city            text    NOT NULL,
    customer_state           char(2) NOT NULL
);

CREATE TABLE olist.sellers (
    seller_id              text PRIMARY KEY,
    seller_zip_code_prefix char(5) NOT NULL,
    seller_city            text    NOT NULL,
    seller_state           char(2) NOT NULL
);

-- No foreign key to the translation table: the source has two categories
-- (pc_gamer, portateis_cozinha_e_preparadores_de_alimentos) without a translation.
CREATE TABLE olist.products (
    product_id                 text PRIMARY KEY,
    product_category_name      text,
    product_name_lenght        integer,
    product_description_lenght integer,
    product_photos_qty         integer,
    product_weight_g           integer,
    product_length_cm          integer,
    product_height_cm          integer,
    product_width_cm           integer
);

CREATE TABLE olist.orders (
    order_id                      text PRIMARY KEY,
    customer_id                   text      NOT NULL REFERENCES olist.customers (customer_id),
    order_status                  text      NOT NULL,
    order_purchase_timestamp      timestamp NOT NULL,
    order_approved_at             timestamp,
    order_delivered_carrier_date  timestamp,
    order_delivered_customer_date timestamp,
    order_estimated_delivery_date timestamp NOT NULL
);

CREATE TABLE olist.order_items (
    order_id            text          NOT NULL REFERENCES olist.orders (order_id),
    order_item_id       integer       NOT NULL,
    product_id          text          NOT NULL REFERENCES olist.products (product_id),
    seller_id           text          NOT NULL REFERENCES olist.sellers (seller_id),
    shipping_limit_date timestamp     NOT NULL,
    price               numeric(10,2) NOT NULL,
    freight_value       numeric(10,2) NOT NULL,
    PRIMARY KEY (order_id, order_item_id)
);

CREATE TABLE olist.order_payments (
    order_id             text          NOT NULL REFERENCES olist.orders (order_id),
    payment_sequential   integer       NOT NULL,
    payment_type         text          NOT NULL,
    payment_installments integer       NOT NULL,
    payment_value        numeric(10,2) NOT NULL,
    PRIMARY KEY (order_id, payment_sequential)
);

-- review_id alone is not unique in the source (814 duplicates): the same review
-- can cover several orders. The pair (review_id, order_id) is unique.
CREATE TABLE olist.order_reviews (
    review_id               text      NOT NULL,
    order_id                text      NOT NULL REFERENCES olist.orders (order_id),
    review_score            smallint  NOT NULL CHECK (review_score BETWEEN 1 AND 5),
    review_comment_title    text,
    review_comment_message  text,
    review_creation_date    timestamp NOT NULL,
    review_answer_timestamp timestamp NOT NULL,
    PRIMARY KEY (review_id, order_id)
);

-- About 1 million rows with many duplicates per zip code prefix, so it gets a
-- surrogate key. Customer and seller zip codes are not all present here, so no FK.
CREATE TABLE olist.geolocation (
    id                          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    geolocation_zip_code_prefix char(5)          NOT NULL,
    geolocation_lat             double precision NOT NULL,
    geolocation_lng             double precision NOT NULL,
    geolocation_city            text             NOT NULL,
    geolocation_state           char(2)          NOT NULL
);

-- Indexes for foreign keys and the most common filters (PostgreSQL does not
-- index foreign key columns automatically, unlike primary keys).
CREATE INDEX ix_orders_customer_id        ON olist.orders (customer_id);
CREATE INDEX ix_orders_purchase_timestamp ON olist.orders (order_purchase_timestamp);
CREATE INDEX ix_orders_status             ON olist.orders (order_status);
CREATE INDEX ix_order_items_product_id    ON olist.order_items (product_id);
CREATE INDEX ix_order_items_seller_id     ON olist.order_items (seller_id);
CREATE INDEX ix_order_reviews_order_id    ON olist.order_reviews (order_id);
CREATE INDEX ix_customers_unique_id       ON olist.customers (customer_unique_id);
CREATE INDEX ix_customers_state           ON olist.customers (customer_state);
CREATE INDEX ix_sellers_state             ON olist.sellers (seller_state);
CREATE INDEX ix_products_category         ON olist.products (product_category_name);
CREATE INDEX ix_geolocation_zip           ON olist.geolocation (geolocation_zip_code_prefix);
