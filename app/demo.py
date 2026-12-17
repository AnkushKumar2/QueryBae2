"""Built-in sample database (SQLite) built from the CSVs in Database/ so the app can be tried
without a MySQL server."""
import os

import pandas as pd
from sqlalchemy import create_engine, text

from . import config

CSV_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Database")

DDL = [
    """CREATE TABLE customers (customer_id VARCHAR(10) PRIMARY KEY, company_name VARCHAR(80),
       contact_name VARCHAR(80), city VARCHAR(40), country VARCHAR(40))""",
    """CREATE TABLE suppliers (supplier_id INTEGER PRIMARY KEY, company_name VARCHAR(80),
       contact_name VARCHAR(80), city VARCHAR(40), country VARCHAR(40))""",
    """CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_name VARCHAR(80),
       supplier_id INTEGER REFERENCES suppliers(supplier_id), category VARCHAR(40), unit_price REAL)""",
    """CREATE TABLE orders (order_id INTEGER PRIMARY KEY,
       customer_id VARCHAR(10) REFERENCES customers(customer_id), order_date DATE,
       ship_city VARCHAR(40), freight REAL)""",
    """CREATE TABLE order_details (order_id INTEGER REFERENCES orders(order_id),
       product_id INTEGER REFERENCES products(product_id), quantity INTEGER, unit_price REAL,
       PRIMARY KEY (order_id, product_id))""",
]
ORDER = ["customers", "suppliers", "products", "orders", "order_details"]


def demo_url() -> str:
    os.makedirs(config.DEMO_DIR, exist_ok=True)
    path = os.path.abspath(os.path.join(config.DEMO_DIR, "demo.sqlite"))
    if not os.path.exists(path):
        eng = create_engine(f"sqlite:///{path}")
        with eng.begin() as conn:
            for stmt in DDL:
                conn.execute(text(stmt))
            for table in ORDER:
                df = pd.read_csv(os.path.join(CSV_DIR, f"{table}.csv"))
                if "order_date" in df.columns:
                    df["order_date"] = pd.to_datetime(df["order_date"]).dt.date
                df.to_sql(table, conn, if_exists="append", index=False)
        eng.dispose()
    return f"sqlite:///{path}"
