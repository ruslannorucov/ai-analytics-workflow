"""The raw Olist tables and where their CSV files are kept."""

from pathlib import Path

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[4] / "data" / "raw"

# Raw tables in foreign key order (parents first): (table, source file, expected rows).
OLIST_TABLES = [
    ("product_category_name_translation", "product_category_name_translation.csv", 71),
    ("customers", "olist_customers_dataset.csv", 99_441),
    ("sellers", "olist_sellers_dataset.csv", 3_095),
    ("products", "olist_products_dataset.csv", 32_951),
    ("orders", "olist_orders_dataset.csv", 99_441),
    ("order_items", "olist_order_items_dataset.csv", 112_650),
    ("order_payments", "olist_order_payments_dataset.csv", 103_886),
    ("order_reviews", "olist_order_reviews_dataset.csv", 99_224),
    ("geolocation", "olist_geolocation_dataset.csv", 1_000_163),
]
