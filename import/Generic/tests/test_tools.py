import json
import os
import sys
import tempfile
import time
import unittest

import pandas as pd

GENERIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if GENERIC_DIR not in sys.path:
    sys.path.insert(0, GENERIC_DIR)

from utils.tools import (
    apply_mapping_to_dataframe,
    delete_from_snapshot,
    get_custom_mappings,
    get_snapshot,
    is_success_request,
    merge_mapping,
    snapshot_records,
    successful_patch_records,
)


def parquet_available():
    try:
        import pyarrow  # noqa: F401
        return True
    except Exception:
        try:
            import fastparquet  # noqa: F401
            return True
        except Exception:
            return False


class ToolsTests(unittest.TestCase):
    def test_snapshot_csv_default_compatibility_update_delete(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data = pd.DataFrame({"id": [1, 2], "name": ["a", "b"]})
            returned = snapshot_records(data, "products", tmpdir)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "products.snapshot.csv")))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "products.snapshot.parquet")))
            self.assertEqual(len(returned), 2)

            snap = get_snapshot("products", tmpdir)
            self.assertEqual(list(snap["id"]), ["1", "2"])

            changed = snapshot_records(pd.DataFrame({"id": [2, 3], "name": ["b2", "c"]}), "products", tmpdir)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "products.snapshot.csv")))
            # Preserve existing Generic semantics: return rows whose pk is not present on both sides.
            self.assertEqual(set(changed["id"]), {"1", "3"})

            remaining = delete_from_snapshot(pd.DataFrame({"id": [2]}), "products", tmpdir)
            self.assertNotIn("2", set(remaining["id"]))

    @unittest.skipUnless(parquet_available(), "no parquet engine installed")
    def test_snapshot_parquet_opt_in_read_update_delete_and_mixed_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data = pd.DataFrame({"id": [1, "2"], "productId": [10, "11"], "value": ["a", "b"]})
            snapshot_records(data, "products", tmpdir, snapshot_format="parquet")
            parquet_path = os.path.join(tmpdir, "products.snapshot.parquet")
            self.assertTrue(os.path.exists(parquet_path))

            snap = get_snapshot("products", tmpdir)
            self.assertEqual(list(snap["id"].astype(str)), ["1", "2"])

            snapshot_records(pd.DataFrame({"id": ["2", 3], "productId": ["11", 12], "value": ["b2", "c"]}), "products", tmpdir)
            self.assertTrue(os.path.exists(parquet_path))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "products.snapshot.csv")))

            remaining = delete_from_snapshot(pd.DataFrame({"id": ["1"]}), "products", tmpdir)
            self.assertNotIn("1", set(remaining["id"].astype(str)))

    def test_get_snapshot_prefers_existing_parquet_when_available(self):
        if not parquet_available():
            self.skipTest("no parquet engine installed")
        with tempfile.TemporaryDirectory() as tmpdir:
            pd.DataFrame({"id": ["csv"], "name": ["csv"]}).to_csv(os.path.join(tmpdir, "s.snapshot.csv"), index=False)
            pd.DataFrame({"id": ["parquet"], "name": ["parquet"]}).to_parquet(os.path.join(tmpdir, "s.snapshot.parquet"), index=False)
            self.assertEqual(get_snapshot("s", tmpdir).iloc[0]["id"], "parquet")

    def test_custom_mapping_pure_and_explicit_mapping_contracts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "config.json")
            config = {
                "custom_mappings": {
                    "products": {"name": "ProductName", "ignored": None},
                    "suppliers": {},
                    "supplier_products/changed": {"price": "Cost", "nested": {"drop": None, "keep": "value"}},
                }
            }
            with open(path, "w") as f:
                json.dump(config, f, indent=2)
            with open(path) as f:
                before = f.read()
            before_mtime = os.path.getmtime(path)
            time.sleep(0.01)
            self.assertEqual(
                get_custom_mappings(path),
                ({"name": "ProductName"}, None, {"price": "Cost", "nested": {"keep": "value"}}),
            )
            with open(path) as f:
                after = f.read()
            self.assertEqual(after, before)
            self.assertEqual(os.path.getmtime(path), before_mtime)

        base = {"name": "Name", "sku": "Sku"}
        custom = {"name": "ProductName", "ignored": "Nope"}
        self.assertEqual(merge_mapping(base, custom), {"name": "ProductName", "sku": "Sku"})
        df = pd.DataFrame({"ProductName": ["A"], "Sku": ["S1"], "Nope": ["x"]})
        mapped = apply_mapping_to_dataframe(df, base, custom)
        self.assertEqual(mapped.to_dict("list"), {"name": ["A"], "sku": ["S1"]})
        self.assertIsNone(apply_mapping_to_dataframe(pd.DataFrame(), base))

    def test_status_filtering(self):
        self.assertTrue(is_success_request("204"))
        self.assertFalse(is_success_request("300"))
        self.assertFalse(is_success_request(None))
        records = pd.DataFrame({"id": [1, 2, 3], "response_code": [200, "201", 500]})
        successful = successful_patch_records(records)
        self.assertEqual(successful.to_dict("list"), {"id": [1, 2]})
        self.assertEqual(len(successful_patch_records(pd.DataFrame({"id": [1]}))), 0)
        self.assertIsNone(successful_patch_records(None))


if __name__ == "__main__":
    unittest.main()
