import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

EXPORT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXPORT_DIR))

from utils.tools import (
    apply_exact_lot_size_export_rules,
    get_snaphot,
    get_unit_conversion_units,
)


class ExactLotConversionTests(unittest.TestCase):
    def test_only_non_identity_factors_are_conversion_units(self):
        units = get_unit_conversion_units(
            [
                {"unit": "GAL", "factor": 3785},
                {"Unit": "pc", "Factor": 1},
            ]
        )

        self.assertEqual(units, {"gal"})

    def test_purchase_lot_size_is_not_used_as_pc_conversion_factor(self):
        lines = pd.DataFrame(
            [
                {
                    "buyOrderId": 6091245,
                    "line_id": 82975016,
                    "quantity": 2000,
                    "lot_size": 1000,
                    "PurchaseUnit": "pc",
                },
                {
                    "buyOrderId": 6091396,
                    "line_id": 82982016,
                    "quantity": 2000,
                    "lot_size": 500,
                    "PurchaseUnit": "pc",
                },
            ]
        )

        result = apply_exact_lot_size_export_rules(
            lines,
            use_lot=True,
            use_purchase_lot_size=True,
            unit_filter=True,
            unit_conversion_units={"gal"},
        )
        if result is None:
            self.fail("Expected buy-order-line output")

        self.assertEqual(result["lot_size"].tolist(), [1, 1])
        self.assertEqual((result["quantity"] / result["lot_size"]).tolist(), [2000, 2000])

    def test_configured_gallon_conversion_keeps_xavier_behavior(self):
        lines = pd.DataFrame(
            [
                {
                    "buyOrderId": "gallon-regression-fixture",
                    "line_id": "gallon-line",
                    "quantity": 3785,
                    "lot_size": 3785,
                    "PurchaseUnit": " GAL ",
                }
            ]
        )

        result = apply_exact_lot_size_export_rules(
            lines,
            use_lot=True,
            use_purchase_lot_size=True,
            unit_filter=True,
            unit_conversion_units={"gal"},
        )
        if result is None:
            self.fail("Expected buy-order-line output")

        self.assertEqual(result.loc[0, "lot_size"], 3785)
        self.assertEqual(result.loc[0, "quantity"] / result.loc[0, "lot_size"], 1)

    def test_missing_conversion_metadata_falls_back_to_original_safeguard(self):
        lines = pd.DataFrame([{"quantity": 2000, "lot_size": 1000}])

        result = apply_exact_lot_size_export_rules(
            lines,
            use_lot=True,
            use_purchase_lot_size=True,
            unit_filter=True,
            unit_conversion_units={"gal"},
        )
        if result is None:
            self.fail("Expected buy-order-line output")

        self.assertEqual(result.loc[0, "lot_size"], 1)

    def test_disposable_supplier_snapshot_dry_run(self):
        supplier_products = pd.DataFrame(
            [
                {
                    "supplier_optiply_id": 523358,
                    "product_optiply_id": 20543222,
                    "lot_size": 1000,
                    "PurchaseUnit": "pc",
                },
                {
                    "supplier_optiply_id": 523289,
                    "product_optiply_id": 20543915,
                    "lot_size": 500,
                    "PurchaseUnit": "pc",
                },
                {
                    "supplier_optiply_id": 999999,
                    "product_optiply_id": 999999,
                    "lot_size": 3785,
                    "PurchaseUnit": "GAL",
                },
            ]
        )
        buy_order_lines = pd.DataFrame(
            [
                {"buyOrderId": 6091245, "supplierId": 523358, "productId": 20543222, "quantity": 2000},
                {"buyOrderId": 6091396, "supplierId": 523289, "productId": 20543915, "quantity": 2000},
                {"buyOrderId": "gallon-fixture", "supplierId": 999999, "productId": 999999, "quantity": 3785},
            ]
        )

        with tempfile.TemporaryDirectory() as snapshot_dir:
            supplier_products.to_csv(
                Path(snapshot_dir) / "supplier_products.snapshot.csv",
                index=False,
            )
            snapshot = get_snaphot("supplier_products", snapshot_dir)

        merged_lines = buy_order_lines.merge(
            snapshot,
            how="left",
            left_on=["productId", "supplierId"],
            right_on=["product_optiply_id", "supplier_optiply_id"],
        )
        result = apply_exact_lot_size_export_rules(
            merged_lines,
            use_lot=True,
            use_purchase_lot_size=True,
            unit_filter=True,
            unit_conversion_units={"gal"},
        )
        if result is None:
            self.fail("Expected buy-order-line output")

        exact_quantities = result["quantity"] / result["lot_size"]
        self.assertEqual(exact_quantities.tolist(), [2000, 2000, 1])

    def test_export_notebook_uses_the_tested_rules_with_purchase_unit(self):
        notebook_path = EXPORT_DIR / "etl.ipynb"
        try:
            notebook = json.loads(notebook_path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            self.fail(f"Could not read export notebook: {error}")
        source = "\n".join("".join(cell.get("source", [])) for cell in notebook["cells"])

        self.assertIn("get_unit_conversion_units(config.get(\"unit_factors\"))", source)
        self.assertIn("supplier_product_columns.append(\"PurchaseUnit\")", source)
        self.assertIn("bo_lines = apply_exact_lot_size_export_rules(", source)


if __name__ == "__main__":
    unittest.main()
