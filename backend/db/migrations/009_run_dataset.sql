-- 009: Each run records the dataset it analysed (M1: several datasets per server).
-- The dataset id names a template in backend/app/datasets/templates/<id>.toml.
-- Runs recorded before this migration analysed the Olist e-commerce data.

ALTER TABLE app.runs ADD COLUMN dataset text NOT NULL DEFAULT 'ecommerce'
    CHECK (dataset ~ '^[a-z][a-z0-9_]*$');
COMMENT ON COLUMN app.runs.dataset IS 'Dataset the run analysed: the id of its template, e.g. restaurant or ecommerce.';
