from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from inventory_email_agent.config import DATASET_PATH, get_database_path


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS inventory_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    country_name TEXT NOT NULL,
    warehouse_address TEXT NOT NULL,
    warehouse_name TEXT NOT NULL,
    product_name TEXT NOT NULL,
    product_description TEXT NOT NULL,
    product_standard_cost REAL NOT NULL,
    product_list_price REAL NOT NULL,
    per_unit_price REAL NOT NULL,
    total_item_quantity INTEGER NOT NULL
);
"""


def initialize_database(
    dataset_path: Path | None = None,
    db_path: Path | None = None,
) -> Path:
    dataset = dataset_path or DATASET_PATH
    database = db_path or get_database_path()

    if not dataset.exists():
        raise FileNotFoundError(f"Dataset not found at {dataset}")

    database.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(database) as connection:
        cursor = connection.cursor()
        cursor.execute(CREATE_TABLE_SQL)
        cursor.execute("DELETE FROM inventory_records")

        with dataset.open(newline="", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file)
            rows = [
                (
                    row["CountryName"].strip(),
                    row["WarehouseAddress"].strip(),
                    row["WarehouseName"].strip(),
                    row["ProductName"].strip(),
                    row["ProductDescription"].strip(),
                    float(row["ProductStandardCost"]),
                    float(row["ProductListPrice"]),
                    float(row["PerUnitPrice"]),
                    int(row["TotalItemQuantity"]),
                )
                for row in reader
            ]

        cursor.executemany(
            """
            INSERT INTO inventory_records (
                country_name,
                warehouse_address,
                warehouse_name,
                product_name,
                product_description,
                product_standard_cost,
                product_list_price,
                per_unit_price,
                total_item_quantity
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        connection.commit()

    return database


def get_schema_text() -> str:
    return (
        "Table: inventory_records\n"
        "Columns:\n"
        "- id INTEGER PRIMARY KEY\n"
        "- country_name TEXT\n"
        "- warehouse_address TEXT\n"
        "- warehouse_name TEXT\n"
        "- product_name TEXT\n"
        "- product_description TEXT\n"
        "- product_standard_cost REAL\n"
        "- product_list_price REAL\n"
        "- per_unit_price REAL\n"
        "- total_item_quantity INTEGER\n"
    )


def main() -> None:
    database = initialize_database()
    print(f"SQLite database created at {database}")


if __name__ == "__main__":
    main()

