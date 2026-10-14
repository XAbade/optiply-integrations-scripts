"""Synthetic cutover test for the WooCommerce SDK ETL: legacy checkpoints are converted without re-POSTs,
and rollback (convert.py) followed by a second cutover creates no duplicates.

Run from the repository root with the ETL's requirements installed:
  pip install -r import/woocommerce-optiply-sdk/requirements.txt
  python3 -m unittest discover -s snapshot_converter/woocommerce_sdk -p test_convert.py
"""

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from convert import reverse

NOTEBOOK = Path(__file__).resolve().parents[2] / "import/woocommerce-optiply-sdk/etl.ipynb"
PRODUCT = {"id": "1", "name": "Mug", "type": "simple", "status": "publish", "sku": "MUG-1", "price": "9.95",
           "virtual": "False", "downloadable": "False", "manage_stock": "True", "stock_quantity": "4",
           "date_created_gmt": "2024-01-01T00:00:00"}
ORDER = {"id": "10", "status": "completed", "date_created_gmt": "2024-02-01T10:00:00",
         "date_modified_gmt": "2024-02-02T10:00:00", "total": "9.95",
         "line_items": "[{'id': 100, 'product_id': 1, 'variation_id': 0, 'quantity': 1, 'subtotal': '9.95'}]"}


def legacy_product(article_code, optiply_id):
    return {"name": "Mug", "skuCode": "MUG-1", "articleCode": article_code, "price": "9.95", "stockLevel": "4",
            "status": "enabled", "date_modified_gmt": "2024-01-01 00:00:00+00:00",
            "date_created_gmt": "2024-01-01 00:00:00+00:00", "unlimitedStock": "False",
            "optiply_id": optiply_id, "optiply_uuid": f"uuid-{optiply_id}"}


def legacy_order(order_id, optiply_id):
    return {"id": order_id, "totalValue": "9.95", "placed": "2024-02-01T10:00:00", "completed": "2024-02-02T10:00:00",
            "status": "completed", "optiply_id": optiply_id, "optiply_uuid": f"uuid-{optiply_id}"}


class CutoverTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.snapshots = self.root / "snapshots"
        (self.root / "sync-output").mkdir()
        self.snapshots.mkdir()
        (self.snapshots / "tenant-config.json").write_text(json.dumps(
            {"apiCredentials": {"hotglue_test": True, "account_id": 1, "couplingId": 1}}))
        cells = json.loads(NOTEBOOK.read_text())["cells"]
        self.script = self.root / "etl.py"
        self.script.write_text("\n\n".join("".join(c["source"]) for c in cells if c["cell_type"] == "code"))

    def write(self, path, rows):
        pd.DataFrame(rows, dtype=object).to_csv(path, index=False)

    def run_etl(self, products, orders):
        """Run the notebook on this input; return the methods of the requests it would send."""
        self.write(self.root / "sync-output/products.csv", products)
        self.write(self.root / "sync-output/orders.csv", orders)
        output = self.root / "etl-output/test_output.csv"
        output.unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ("USER_ID", "TENANT")}
        subprocess.run([sys.executable, str(self.script)], cwd=self.root, env={**env, "ROOT_DIR": str(self.root)},
                       check=True, capture_output=True)
        return [row["method"] for row in csv.DictReader(output.open())] if output.exists() else []

    def test_cutover_rollback_and_second_cutover_create_nothing_known(self):
        self.write(self.snapshots / "products.snapshot.csv", [legacy_product("1", "501")])
        self.write(self.snapshots / "orders.snapshot.csv", [legacy_order("10", "901")])

        self.assertNotIn("POST", self.run_etl([PRODUCT], [ORDER]))
        products = pd.read_csv(self.snapshots / "products.snapshot.csv", dtype=object)
        self.assertEqual(products.set_index("remoteId").loc["1", "optiply_id"], "501")
        sell_orders = pd.read_csv(self.snapshots / "sell_orders.snapshot.csv", dtype=object)
        self.assertEqual(sell_orders.set_index("remoteId").loc["10", "optiply_id"], "901")

        # Rollback, then the legacy ETL creates product 2 and order 11 in its own checkpoint format.
        reverse(self.snapshots)
        products = pd.read_csv(self.snapshots / "products.snapshot.csv", dtype=object)
        self.write(self.snapshots / "products.snapshot.csv",
                   products.to_dict("records") + [legacy_product("2", "502")])
        orders = pd.read_csv(self.snapshots / "orders.snapshot.csv", dtype=object)
        self.write(self.snapshots / "orders.snapshot.csv", orders.to_dict("records") + [legacy_order("11", "902")])

        second_order = {**ORDER, "id": "11",
                        "line_items": "[{'id': 101, 'product_id': 2, 'variation_id': 0, 'quantity': 1, 'subtotal': '9.95'}]"}
        self.assertNotIn("POST", self.run_etl([PRODUCT, {**PRODUCT, "id": "2"}], [ORDER, second_order]))


if __name__ == "__main__":
    unittest.main()
