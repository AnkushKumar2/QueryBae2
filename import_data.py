"""Load the sample CSVs in Database/ into a MySQL database (optional; for trying QueryBae).

    DB_HOST=localhost DB_USER=root DB_PASSWORD=... DB_NAME=querybae python import_data.py
"""
import os

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

load_dotenv()
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Database")

DDL = {
    "customers": """CREATE TABLE customers (customer_id VARCHAR(10) PRIMARY KEY, company_name VARCHAR(80),
        contact_name VARCHAR(80), city VARCHAR(40), country VARCHAR(40))""",
    "suppliers": """CREATE TABLE suppliers (supplier_id INT PRIMARY KEY, company_name VARCHAR(80),
        contact_name VARCHAR(80), city VARCHAR(40), country VARCHAR(40))""",
    "products": """CREATE TABLE products (product_id INT PRIMARY KEY, product_name VARCHAR(80),
        supplier_id INT, category VARCHAR(40), unit_price DECIMAL(10,2),
        FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id))""",
    "orders": """CREATE TABLE orders (order_id INT PRIMARY KEY, customer_id VARCHAR(10), order_date DATE,
        ship_city VARCHAR(40), freight DECIMAL(10,2),
        FOREIGN KEY (customer_id) REFERENCES customers(customer_id))""",
    "order_details": """CREATE TABLE order_details (order_id INT, product_id INT, quantity INT,
        unit_price DECIMAL(10,2), PRIMARY KEY (order_id, product_id),
        FOREIGN KEY (order_id) REFERENCES orders(order_id),
        FOREIGN KEY (product_id) REFERENCES products(product_id))""",
}  # insertion order matters because of the foreign keys

engine = create_engine(
    URL.create(
        "mysql+pymysql",
        username=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", 3306)),
        database=os.getenv("DB_NAME", "querybae"),
    )
)

with engine.begin() as conn:
    for table in reversed(list(DDL)):
        conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
    for table, ddl in DDL.items():
        conn.execute(text(ddl))
        df = pd.read_csv(os.path.join(DATA_DIR, f"{table}.csv"))
        if "order_date" in df.columns:
            df["order_date"] = pd.to_datetime(df["order_date"]).dt.date
        df.to_sql(table, conn, if_exists="append", index=False)
        print(f"{table}: {len(df)} rows imported")
