-- 007: Raw tables of the restaurant demo (M1).
-- A fictional group of three restaurants in Baku ("Demo Bistro Group"). The
-- tables follow the structure of a real restaurant POS (point of sale) system:
-- branches, tables, staff and shifts, a menu with price history, loyalty
-- members, checks (orders) with their lines and payments, and reservations.
-- The data is synthetic: scripts/load_restaurant.py generates it with a fixed
-- seed (scripts/restaurant_demo.py), so every load produces the same numbers.
--
-- Like "olist", this schema is the raw layer: only the admin role reads it.
-- AI agents read the documented views in "restaurant_analytics" (migration 008).
-- Timestamps are Baku local time (UTC+4), as a POS records them.

CREATE SCHEMA IF NOT EXISTS restaurant;
REVOKE ALL ON SCHEMA restaurant FROM PUBLIC;
COMMENT ON SCHEMA restaurant IS 'Raw restaurant demo data (synthetic POS data of a fictional restaurant group). Not visible to AI agents.';

CREATE TABLE restaurant.branches (
    branch_id   smallint PRIMARY KEY,
    name        text     NOT NULL UNIQUE,
    district    text     NOT NULL,
    opened_on   date     NOT NULL,
    seats       smallint NOT NULL CHECK (seats > 0),
    has_terrace boolean  NOT NULL
);

CREATE TABLE restaurant.dining_tables (
    table_id     integer  PRIMARY KEY,
    branch_id    smallint NOT NULL REFERENCES restaurant.branches (branch_id),
    table_number smallint NOT NULL,
    seats        smallint NOT NULL CHECK (seats > 0),
    area         text     NOT NULL CHECK (area IN ('hall', 'terrace')),
    UNIQUE (branch_id, table_number)
);

-- Staff are stored by code, never by name: the demo holds no personal data.
CREATE TABLE restaurant.staff (
    staff_id    integer      PRIMARY KEY,
    staff_code  text         NOT NULL UNIQUE,
    branch_id   smallint     NOT NULL REFERENCES restaurant.branches (branch_id),
    role        text         NOT NULL CHECK (role IN ('manager', 'waiter', 'cook', 'cashier', 'courier')),
    hired_on    date         NOT NULL,
    left_on     date,
    hourly_wage numeric(6,2) NOT NULL CHECK (hourly_wage > 0)
);

CREATE TABLE restaurant.shifts (
    shift_id   bigint    PRIMARY KEY,
    staff_id   integer   NOT NULL REFERENCES restaurant.staff (staff_id),
    branch_id  smallint  NOT NULL REFERENCES restaurant.branches (branch_id),
    shift_date date      NOT NULL,
    started_at timestamp NOT NULL,
    ended_at   timestamp NOT NULL,
    CHECK (ended_at > started_at)
);

CREATE TABLE restaurant.menu_categories (
    category_id smallint PRIMARY KEY,
    name        text     NOT NULL UNIQUE,
    course      text     NOT NULL CHECK (course IN ('food', 'drink'))
);

CREATE TABLE restaurant.menu_items (
    item_id     integer  PRIMARY KEY,
    category_id smallint NOT NULL REFERENCES restaurant.menu_categories (category_id),
    name        text     NOT NULL UNIQUE,
    launched_on date     NOT NULL,
    is_active   boolean  NOT NULL
);

-- Price and food cost of each item over time. unit_cost is the cost of the
-- ingredients of one portion; it is NULL when the kitchen has not costed the
-- recipe yet. valid_to is NULL for the current row.
CREATE TABLE restaurant.menu_price_history (
    item_id    integer      NOT NULL REFERENCES restaurant.menu_items (item_id),
    valid_from date         NOT NULL,
    valid_to   date,
    price      numeric(8,2) NOT NULL CHECK (price > 0),
    unit_cost  numeric(8,2),
    PRIMARY KEY (item_id, valid_from)
);

-- Loyalty programme members, without names or phone numbers.
CREATE TABLE restaurant.customers (
    customer_id integer PRIMARY KEY,
    joined_on   date    NOT NULL,
    segment     text    NOT NULL CHECK (segment IN ('regular', 'family', 'business', 'student')),
    birth_year  smallint
);

-- One row per check. order_id = yyyymmdd * 10000 + branch * 1000 + sequence of the day.
CREATE TABLE restaurant.orders (
    order_id        bigint       PRIMARY KEY,
    branch_id       smallint     NOT NULL REFERENCES restaurant.branches (branch_id),
    table_id        integer      REFERENCES restaurant.dining_tables (table_id),
    waiter_id       integer      REFERENCES restaurant.staff (staff_id),
    customer_id     integer      REFERENCES restaurant.customers (customer_id),
    channel         text         NOT NULL CHECK (channel IN ('dine_in', 'takeaway', 'delivery')),
    status          text         NOT NULL CHECK (status IN ('completed', 'cancelled', 'refunded')),
    opened_at       timestamp    NOT NULL,
    closed_at       timestamp,
    guests          smallint     NOT NULL CHECK (guests > 0),
    discount_amount numeric(8,2) NOT NULL DEFAULT 0,
    discount_reason text,
    service_charge  numeric(8,2) NOT NULL DEFAULT 0
);

CREATE TABLE restaurant.order_items (
    order_id    bigint       NOT NULL REFERENCES restaurant.orders (order_id),
    line_no     smallint     NOT NULL,
    item_id     integer      NOT NULL REFERENCES restaurant.menu_items (item_id),
    quantity    smallint     NOT NULL,
    unit_price  numeric(8,2) NOT NULL,
    voided      boolean      NOT NULL DEFAULT false,
    void_reason text,
    PRIMARY KEY (order_id, line_no)
);

CREATE TABLE restaurant.payments (
    payment_id bigint       PRIMARY KEY,
    order_id   bigint       NOT NULL REFERENCES restaurant.orders (order_id),
    method     text         NOT NULL CHECK (method IN ('cash', 'card', 'online')),
    amount     numeric(9,2) NOT NULL,
    tip        numeric(8,2) NOT NULL DEFAULT 0,
    paid_at    timestamp    NOT NULL
);

CREATE TABLE restaurant.reservations (
    reservation_id bigint    PRIMARY KEY,
    branch_id      smallint  NOT NULL REFERENCES restaurant.branches (branch_id),
    customer_id    integer   REFERENCES restaurant.customers (customer_id),
    created_at     timestamp NOT NULL,
    reserved_for   timestamp NOT NULL,
    party_size     smallint  NOT NULL CHECK (party_size > 0),
    source         text      NOT NULL CHECK (source IN ('phone', 'website', 'walk_in', 'app')),
    status         text      NOT NULL CHECK (status IN ('honored', 'no_show', 'cancelled'))
);

-- Indexes for the analytical views (joins and date filters).
CREATE INDEX ON restaurant.orders (branch_id, opened_at);
CREATE INDEX ON restaurant.order_items (item_id);
CREATE INDEX ON restaurant.payments (order_id);
CREATE INDEX ON restaurant.shifts (branch_id, shift_date);
CREATE INDEX ON restaurant.reservations (branch_id, reserved_for);
