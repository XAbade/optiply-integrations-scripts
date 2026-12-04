"""Run isolated conversion cells with synthetic snapshots; never run request cells."""
import ast
import contextlib
import io
import json
from pathlib import Path
import unittest

import pandas as pd

NOTEBOOK = Path(__file__).resolve().parents[1] / "etl.ipynb"


def convert(config, snapshots=None, target="exact"):
    notebook = json.loads(NOTEBOOK.read_text())
    cells = ["".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code"]
    setup = next(source for source in cells if "use_lot = config.get" in source)
    buy_orders = next(source for source in cells if "bo_lines = fill_products(bo_lines)" in source)
    branch = next(node for node in ast.walk(ast.parse(buy_orders)) if isinstance(node, ast.If) and ast.unparse(node.test) == "not use_lot")
    reads = []

    def snapshot(name, directory):
        reads.append(name)
        frame = (snapshots or {}).get(name)
        return frame.copy(deep=True) if frame is not None else None

    scope = {
        "target": target, "config": config, "SNAPSHOT_DIR": "unused",
        "get_snaphot": snapshot,
        "bo_lines": pd.DataFrame([
            {"product_remoteId": "item-a", "quantity": 1000, "lot_size": 12, "PurchaseUnit": "box"},
            {"product_remoteId": "item-b", "quantity": 24, "lot_size": 12, "PurchaseUnit": "each"},
        ]),
    }
    with contextlib.redirect_stdout(io.StringIO()):
        exec(compile(setup, "isolated-config", "exec"), scope)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[branch], type_ignores=[])), "isolated-conversion", "exec"), scope)
    return scope["bo_lines"], reads


class WeightConversionTests(unittest.TestCase):
    def setUp(self):
        self.snapshots = {
            "products": pd.DataFrame([
                {"ID": "item-a", "NetWeight": 0.25, "optiply_id": "101.0"},
                {"ID": "item-b", "NetWeight": 0.5, "optiply_id": "102.0"},
            ]),
            "optiply_composed_products": pd.DataFrame([
                {"composedProductId": "201.0", "partProductId": "101.0"},
            ]),
        }
        self.config = {"weight_unit_conversion": True, "useLOT": True, "useLOT_PurchaseLotSize": True}

    def test_flag_absent_or_false_preserves_existing_factors_and_reads_nothing(self):
        cases = [({}, [12, 12]), ({"weight_unit_conversion": False}, [12, 12]),
                 ({"useLOT_PurchaseLotSize": True}, [1, 1]),
                 ({"weight_unit_conversion": False, "useLOT": False}, [1, 1])]
        for config, factors in cases:
            with self.subTest(config=config):
                actual, reads = convert(config)
                self.assertEqual(actual["lot_size"].tolist(), factors)
                self.assertEqual(reads, [])
                self.assertEqual(actual["quantity"].tolist(), [1000, 24])

    def test_enabled_converts_component_only(self):
        actual, _ = convert(self.config, self.snapshots)
        self.assertEqual(actual["lot_size"].tolist(), [250, 1])
        self.assertEqual((actual["quantity"] / actual["lot_size"]).tolist(), [4, 24])

    def test_unit_filter_has_priority(self):
        config = {**self.config, "unit_filter": True, "unit_factors": [{"unit": "box", "factor": 12}]}
        actual, _ = convert(config, self.snapshots)
        self.assertEqual(actual["lot_size"].tolist(), [12, 1])

    def test_missing_snapshots_preserve_existing_fallback(self):
        cases = [{}, {"products": self.snapshots["products"]},
                 {"optiply_composed_products": self.snapshots["optiply_composed_products"]}]
        for snapshots in cases:
            with self.subTest(snapshots=list(snapshots)):
                actual, _ = convert(self.config, snapshots)
                self.assertEqual(actual["lot_size"].tolist(), [1, 1])

    def test_lot_and_purchase_lot_switches_keep_priority(self):
        for flag, factors in [("useLOT", [1, 1]), ("useLOT_PurchaseLotSize", [12, 12])]:
            with self.subTest(flag=flag):
                actual, _ = convert({**self.config, flag: False}, self.snapshots)
                self.assertEqual(actual["lot_size"].tolist(), factors)

    def test_other_targets_ignore_weight_flag(self):
        actual, reads = convert(self.config, target="odoo")
        self.assertEqual(actual["lot_size"].tolist(), [12, 12])
        self.assertEqual(reads, [])

    def test_weight_factor_preserves_integer_truncation(self):
        self.snapshots["products"].loc[0, "NetWeight"] = 0.2509
        actual, _ = convert(self.config, self.snapshots)
        self.assertEqual(actual.loc[0, "lot_size"], 250)


if __name__ == "__main__":
    unittest.main()
