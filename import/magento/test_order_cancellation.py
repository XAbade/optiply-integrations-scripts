"""Exercise notebook SellOrders preprocessing only; no ETL imports or network.

The snapshot reader uses dtype=object to reproduce stored tenant snapshots.
"""
import ast
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pandas as pd


NOTEBOOK = json.loads(Path(__file__).with_name("etl.ipynb").read_text())
SOURCE = next(
    "".join(cell["source"])
    for cell in NOTEBOOK["cells"]
    if cell["cell_type"] == "code"
    and "".join(cell["source"]).startswith('orders = input_data.get("orders")')
)
PREPROCESSING = ast.parse(SOURCE)
ORDERS_BLOCK = PREPROCESSING.body[-1]
STOP = next(
    index for index, node in enumerate(ORDERS_BLOCK.body)
    if isinstance(node, ast.Assign)
    and any(isinstance(target, ast.Name) and target.id == "orders_to_run"
            for target in node.targets)
)
ORDERS_BLOCK.body = ORDERS_BLOCK.body[:STOP]
PREPROCESSING = compile(PREPROCESSING, "import/magento/etl.ipynb:SellOrders-preprocessing", "exec")


class OrderCancellation(unittest.TestCase):
    def execute(self, source_rows, snapshot_rows, statuses=(), pull_all=False):
        orders = pd.DataFrame(source_rows, columns=["entity_id", "state"])
        orders["created_at"] = "2026-01-01 00:00:00"
        orders["updated_at"] = "2026-01-02 00:00:00"
        orders["subtotal"] = 10
        orders["items"] = "[]"
        auth = Mock()
        auth._request.side_effect = [SimpleNamespace(status_code=status) for status in statuses]
        with tempfile.TemporaryDirectory() as directory:
            snapshot_path = Path(directory) / "orders.snapshot.csv"
            pd.DataFrame(snapshot_rows, columns=["entity_id", "optiply_id"]).to_csv(
                snapshot_path, index=False
            )

            def get_snapshot(stream, snapshot_dir):
                self.assertEqual(stream, "orders")
                return pd.read_csv(Path(snapshot_dir) / "orders.snapshot.csv", dtype=object)

            env = {
                "input_data": {"orders": orders},
                "get_snapshot": get_snapshot,
                "SNAPSHOT_DIR": directory,
                "delete_orders": None,
                "pullAllOrders": pull_all,
                "auth": auth,
                "optiply_base_url": "https://optiply.invalid/v1",
                "api_creds": {"account_id": "synthetic-account"},
            }
            with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
                exec(PREPROCESSING, env)
            saved = pd.read_csv(snapshot_path, dtype=object)
        return auth, env["orders"], saved

    def test_known_cancellation_and_completed_dedup(self):
        for convert in (int, str):
            for pull_all in (False, True):
                with self.subTest(source_type=convert.__name__, pull_all=pull_all):
                    auth, pending, saved = self.execute(
                        [(convert(101), "canceled"), (convert(102), "complete"),
                         (convert(103), "complete")],
                        [("101", "501"), ("102", "502")],
                        statuses=[204], pull_all=pull_all,
                    )
                    auth._request.assert_called_once_with(
                        "DELETE",
                        url="https://optiply.invalid/v1/sellOrders/501?accountId=synthetic-account",
                    )
                    self.assertEqual(pending["entity_id"].tolist(), ["103"])
                    self.assertEqual(saved[["entity_id", "optiply_id"]].values.tolist(),
                                     [["102", "502"]])

    def test_unknown_cancellations_never_delete(self):
        auth, pending, saved = self.execute(
            [(104, "canceled"), (105, "canceled")],
            [("102", "502"), ("105", None)],
        )
        auth._request.assert_not_called()
        self.assertTrue(pending.empty)
        self.assertEqual(saved["entity_id"].tolist(), ["102", "105"])
        self.assertTrue(pd.isna(saved.loc[1, "optiply_id"]))

    def test_no_canceled_orders_still_deduplicates(self):
        auth, pending, saved = self.execute(
            [(102, "complete"), (103, "complete")], [("102", "502")],
        )
        auth._request.assert_not_called()
        self.assertEqual(pending["entity_id"].tolist(), ["103"])
        self.assertEqual(saved.values.tolist(), [["102", "502"]])

    def test_only_successful_deletes_remove_snapshot_rows(self):
        auth, pending, saved = self.execute(
            [(101, "canceled"), (102, "canceled")],
            [("101", "501"), ("102", "502"), ("103", "503")],
            statuses=[204, 500],
        )
        self.assertEqual(
            auth._request.call_args_list,
            [unittest.mock.call("DELETE", url=f"https://optiply.invalid/v1/sellOrders/{oid}?accountId=synthetic-account")
             for oid in (501, 502)],
        )
        self.assertTrue(pending.empty)
        self.assertEqual(saved.values.tolist(), [["102", "502"], ["103", "503"]])


if __name__ == "__main__":
    unittest.main()
