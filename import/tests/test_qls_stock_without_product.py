"""Regression for stock-only incremental QLS records in the normal tenant ETL."""

import json
import unittest
from pathlib import Path

import numpy as np
import pandas as pd


NOTEBOOK = Path(__file__).resolve().parents[1] / "qls" / "etl.ipynb"


class QlsStockWithoutProductTest(unittest.TestCase):
    def test_unchanged_stock_does_not_create_variation(self):
        notebook = json.loads(NOTEBOOK.read_text())
        snapshot = pd.DataFrame([{
            "optiply_id": "123", "concat_attributes": "unchanged",
            "status": "enabled", "name": "Fixture socks",
            "articleCode": "remote-product-123", "skuCode": "fixture-sku",
            "price_store": "10", "price_cost": "5",
            "eanCode": "1234567890123", "assembled": False,
            "stockLevel": "0", "createdAtRemote": "2026-01-01T00:00:00Z",
        }])
        context = {
            "pd": pd,
            "products": None,
            "products_stock": pd.DataFrame([{
                "articleCode": "remote-product-123", "stockLevel": "0",
            }]),
            "get_snapshot": lambda name, directory: snapshot.copy(),
            "SNAPSHOT_DIR": "/unused",
            "try_convert_to_int": lambda value: str(int(float(value))),
        }
        exec("".join(notebook["cells"][19]["source"]), context)

        self.assertIsNone(context["products"])

    def test_changed_stock_updates_snapshot_product_without_products_v2_row(self):
        notebook = json.loads(NOTEBOOK.read_text())
        snapshot = pd.DataFrame([{
            "optiply_id": "123",
            "concat_attributes": "previous-stock-minus-three",
            "status": "enabled",
            "name": "Fixture socks",
            "articleCode": "remote-product-123",
            "skuCode": "fixture-sku",
            "price_store": "10",
            "price_cost": "5",
            "eanCode": "1234567890123",
            "assembled": False,
            "stockLevel": "-3",
            "createdAtRemote": "2026-01-01T00:00:00Z",
        }])

        def to_int(value):
            return str(int(float(value)))

        def concat_columns(frame, columns, sep="_|_"):
            return frame[columns].astype(str).agg(sep.join, axis=1)

        context = {
            "pd": pd,
            "np": np,
            "products": None,  # no products_v2 rows in this incremental job
            "products_stock": pd.DataFrame([{
                "articleCode": "remote-product-123", "stockLevel": "0",
            }]),
            "get_snapshot": lambda name, directory: snapshot.copy(),
            "SNAPSHOT_DIR": "/unused",
            "sync_products_without_ean": False,
            "try_convert_to_int": to_int,
            "round_to_2": lambda value: round(float(value), 2),
            "check_price": lambda value: float(value),
            "convert_to_bool": bool,
            "integer_converter": str,
            "concat_columns": concat_columns,
        }
        for cell_index in (19, 20):
            exec("".join(notebook["cells"][cell_index]["source"]), context)

        updates = context["update_products"]
        self.assertIsNotNone(updates)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates.iloc[0]["articleCode"], "remote-product-123")
        self.assertEqual(updates.iloc[0]["stockLevel"], 0)


if __name__ == "__main__":
    unittest.main()
