import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))

from utils.auth import OptiplyAuthenticator


class _SourcesResponse:
    def json(self):
        return [{"tap": "file", "mappings": {"webshop_products": [], "sell_orders": []}}]


class SalesUploadRegression(unittest.TestCase):
    def _run_notebook(self, product_entity_key, rows):
        import requests

        notebook = json.loads((HERE / "etl.ipynb").read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            for name in ("sync-output", "etl-output", "snapshots"):
                (root / name).mkdir()
            rows.to_csv(root / "sync-output" / "sellOrders.csv", index=False)
            mappings = {column: column for column in rows.columns}
            (root / "state.json").write_text(
                json.dumps(
                    {
                        "entity": "sellOrders",
                        "product_entity_key": product_entity_key,
                        "operation": "post",
                        "mappings": mappings,
                    }
                )
            )
            (root / "snapshots" / "tenant-config.json").write_text(
                json.dumps({"importCredentials": {"hotglue_test": True, "account_id": "a", "couplingId": "c"}})
            )
            # A cached row proves the sales path still refreshes products.
            pd.DataFrame(
                [{"id": "stale", "skuCode": "sku-1", "uuid": "old", "updatedAt": "2020-01-01"}]
            ).to_csv(root / "snapshots" / "fe_imports_op_products.snapshot.csv", index=False)

            calls = []

            def fake_get(url, headers=None):
                calls.append(("GET", url))
                return _SourcesResponse()

            def fake_get_data(authenticator, url):
                calls.append(("GET", url))
                self.assertNotIn("sellOrders", url)
                return [
                    {
                        "id": "p1",
                        "attributes": {
                            "skuCode": "sku-1",
                            "eanCode": "ean-1",
                            "uuid": "u1",
                            "updatedAt": "2024-01-01T00:00:00Z",
                        },
                    },
                    {
                        "id": "p2",
                        "attributes": {
                            "skuCode": "sku-2",
                            "eanCode": "ean-2",
                            "uuid": "u2",
                            "updatedAt": "2024-01-01T00:00:00Z",
                        },
                    },
                ]

            original_cwd = os.getcwd()
            with patch.object(requests, "get", fake_get), patch.object(
                OptiplyAuthenticator, "get_data", fake_get_data
            ), patch.dict(os.environ, {"ROOT_DIR": str(root)}):
                os.chdir(root)
                try:
                    namespace = {}
                    for cell in notebook["cells"]:
                        if cell["cell_type"] == "code":
                            exec("".join(cell["source"]), namespace)
                finally:
                    os.chdir(original_cwd)

            singer_text = (root / "etl-output" / "data.singer").read_text()
            return calls, singer_text, (root / "snapshots" / "fe_imports_op_sellOrders.snapshot.csv").exists()

    def test_notebook_emits_flat_grouped_payload_for_both_identifiers(self):
        rows = pd.DataFrame(
            [
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "order_completed": "",
                    "product_sku": "sku-1",
                    "product_ean": "ean-1",
                    "line_quantity": "2",
                    "line_subtotalvalue": "3.50",
                    "line_placed": "",
                },
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "order_completed": "",
                    "product_sku": "sku-1",
                    "product_ean": "ean-1",
                    "line_quantity": "1",
                    "line_subtotalvalue": "",
                    "line_placed": "2024-01-01T01:00:00Z",
                },
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "order_completed": "",
                    "product_sku": "sku-2",
                    "product_ean": "ean-2",
                    "line_quantity": "1",
                    "line_subtotalvalue": "2.00",
                    "line_placed": "",
                },
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "order_completed": "",
                    "product_sku": "not-in-products",
                    "product_ean": "ean-1",
                    "line_quantity": "1",
                    "line_subtotalvalue": "4.00",
                    "line_placed": "",
                },
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "order_completed": "",
                    "product_sku": "sku-1",
                    "product_ean": "not-in-products",
                    "line_quantity": "1",
                    "line_subtotalvalue": "7.00",
                    "line_placed": "",
                },
                {
                    "order_id": "o2",
                    "order_placed": "2024-01-02",
                    "order_completed": "",
                    "product_sku": "not-in-products",
                    "product_ean": "not-in-products",
                    "line_quantity": "1",
                    "line_subtotalvalue": "5",
                    "line_placed": "",
                },
                {
                    "order_id": "o3",
                    "order_placed": "2024-01-03",
                    "order_completed": "2024-01-05",
                    "product_sku": "sku-2",
                    "product_ean": "ean-2",
                    "line_quantity": "1",
                    "line_subtotalvalue": "0",
                    "line_placed": "",
                },
                {
                    "order_id": "o4",
                    "order_placed": "2024-01-04",
                    "order_completed": "2024-01-06",
                    "product_sku": "",
                    "product_ean": "ean-1",
                    "line_quantity": "1",
                    "line_subtotalvalue": "4",
                    "line_placed": "",
                },
            ]
        )

        for selector, expected_orders in (
            ("skuCode", {"o1": (["p1", "p1", "p2", "p1"], 12.5), "o3": (["p2"], 0.0)}),
            (
                "eanCode",
                {
                    "o1": (["p1", "p1", "p2", "p1"], 9.5),
                    "o3": (["p2"], 0.0),
                    "o4": (["p1"], 4.0),
                },
            ),
        ):
            with self.subTest(selector=selector):
                calls, singer_text, sales_snapshot_exists = self._run_notebook(selector, rows)
                singer_lines = [json.loads(line) for line in singer_text.splitlines()]
                schema = singer_lines[0]
                records = [line["record"] for line in singer_lines if line["type"] == "RECORD"]

                self.assertEqual(schema["stream"], "SellOrders")
                self.assertEqual(
                    list(schema["schema"]["properties"]),
                    ["placed", "totalValue", "completed", "line_items"],
                )
                self.assertEqual(schema["schema"]["properties"]["line_items"]["type"], ["string", "null"])
                self.assertEqual(len(records), len(expected_orders))
                self.assertFalse(sales_snapshot_exists)
                self.assertEqual(
                    [url for method, url in calls if method == "GET" and "products" in url],
                    ["https://api.optiply.com/v1/products"],
                )
                self.assertFalse(any("sellOrders" in url for _, url in calls))

                for record in records:
                    self.assertEqual(
                        set(record).difference({"placed", "totalValue", "completed", "line_items"}), set()
                    )
                    self.assertNotIn("id", record)
                    self.assertNotIn("remoteId", record)
                    self.assertNotIn("order_id", record)
                    self.assertIsInstance(record["line_items"], str)
                    self.assertTrue(json.loads(record["line_items"]))

                # Match records by their stable serialized payload values rather than a remote order id.
                by_total = {record["totalValue"]: record for record in records}
                for product_ids, total in expected_orders.values():
                    record = by_total[total]
                    lines = json.loads(record["line_items"])
                    for line in lines:
                        self.assertEqual(set(line).difference({"placed"}), {"productId", "quantity", "subtotalValue"})
                    self.assertEqual([line["productId"] for line in lines], product_ids)
                    self.assertEqual(sum(line["subtotalValue"] for line in lines), total)
                self.assertTrue(any("completed" in record for record in records))
                self.assertTrue(any("completed" not in record for record in records))

                first_lines = json.loads(by_total[next(iter(expected_orders.values()))[1]]["line_items"])
                self.assertNotIn("placed", first_lines[0])
                self.assertEqual(first_lines[1]["placed"], "2024-01-01T01:00:00Z")

    def test_required_fields_and_selector_are_strict(self):
        rows = pd.DataFrame(
            [{"order_placed": "2024-01-01", "product_sku": "sku-1", "line_quantity": "1"}]
        )
        with self.assertRaisesRegex(ValueError, "order_id"):
            self._run_notebook("skuCode", rows)
        with self.assertRaisesRegex(ValueError, "product_entity_key"):
            self._run_notebook("id", rows.assign(order_id="o1"))

    def test_ean_selector_does_not_fallback_to_sku(self):
        rows = pd.DataFrame(
            [
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "product_ean": "ean-1",
                    "product_sku": "wrong-sku",
                    "line_quantity": "1",
                    "line_subtotalvalue": "1",
                }
            ]
        )
        _, singer_text, _ = self._run_notebook("eanCode", rows)
        records = [
            line["record"]
            for line in map(json.loads, singer_text.splitlines())
            if line["type"] == "RECORD"
        ]
        self.assertEqual(json.loads(records[0]["line_items"])[0]["productId"], "p1")

    def test_subtotals_are_rounded_before_total_and_nonfinite_numbers_rejected(self):
        rows = pd.DataFrame(
            [
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "product_sku": "sku-1",
                    "line_quantity": "1",
                    "line_subtotalvalue": "1.236",
                },
                {
                    "order_id": "o1",
                    "order_placed": "2024-01-01",
                    "product_sku": "sku-1",
                    "line_quantity": "1",
                    "line_subtotalvalue": "2.341",
                },
            ]
        )
        _, singer_text, _ = self._run_notebook("skuCode", rows)
        records = [
            line["record"]
            for line in map(json.loads, singer_text.splitlines())
            if line["type"] == "RECORD"
        ]
        output = records[0]
        self.assertEqual(
            [line["subtotalValue"] for line in json.loads(output["line_items"])],
            [1.24, 2.34],
        )
        self.assertEqual(output["totalValue"], 3.58)

        for field in ("line_quantity", "line_subtotalvalue"):
            invalid = rows.iloc[[0]].copy()
            invalid[field] = "Infinity"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "must be finite"):
                self._run_notebook("skuCode", invalid)


if __name__ == "__main__":
    unittest.main()
