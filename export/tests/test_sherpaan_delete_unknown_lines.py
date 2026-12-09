# Runs the notebook's sherpaan_delete_unknown_lines cell against a fake Sherpaan and a fake Optiply.
# python3 -m unittest export/tests/test_sherpaan_delete_unknown_lines.py
import contextlib
import io
import json
import os
import re
import unittest

import pandas as pd

NOTEBOOK = os.path.join(os.path.dirname(__file__), "..", "etl.ipynb")
FAULT = "<soap:Fault><detail><Error><ErrorMessage>Unknown item code {}</ErrorMessage></Error></detail></soap:Fault>"
ITEM = "<ItemInfoResponse><ItemInfoResult><ResponseValue><ItemCode>{}</ItemCode></ResponseValue></ItemInfoResult></ItemInfoResponse>"


class Response:
    def __init__(self, status_code, text):
        self.status_code, self.text = status_code, text


class FakeSherpaan:
    def __init__(self, unknown, forbidden=False):
        self.unknown, self.forbidden, self.calls = unknown, forbidden, []

    def post(self, url, data, headers, timeout):
        item_code = re.search(r"<itemCode>(.*?)</itemCode>", data.decode()).group(1)
        self.calls.append(item_code)
        if self.forbidden:
            return Response(403, "<html>403 Forbidden</html>")
        if item_code in self.unknown:
            return Response(500, FAULT.format(item_code))
        return Response(200, ITEM.format(item_code))


class FakeOptiply:
    def __init__(self, fail_on=None):
        self.fail_on, self.calls = fail_on, []

    def _request(self, method, url):
        self.calls.append((method, url))
        if len(self.calls) == self.fail_on:
            raise Exception("403 Client Error")


def run(sherpaan, optiply):
    with open(NOTEBOOK) as f:
        cells = ["".join(cell["source"]) for cell in json.load(f)["cells"]]
    namespace = {
        "config": {"base_url": "https://sherpaan.test", "shop_id": "1", "security_code": "synthetic"},
        "requests": sherpaan,
        "auth": optiply,
        "api_creds": {"account_id": 1, "couplingId": 2},
        "optiply_base_url": "https://optiply.test/v1",
        "SNAPSHOT_DIR": "",
        "get_snaphot": lambda stream, snapshot_dir: pd.DataFrame({"id": [10, 11, 12], "product_remoteId": ["A", "B", "C"]}),
    }
    # order 1: A known, B unknown; order 2: only B (unknown); order 3: C known and a product that is not in the snapshot
    bo_lines = pd.DataFrame({
        "buyOrderId": [1, 1, 2, 3, 3],
        "id": ["100", "101", "200", "300", "301"],
        "productId": [10, 11, 11, 12, 99],
        "quantity": [1, 2, 3, 4, 5],
        "subtotalValue": ["1.00", "2.00", "3.00", "4.00", "5.00"],
    })
    buy_orders = pd.DataFrame({"id": [1, 2, 3]})
    with contextlib.redirect_stdout(io.StringIO()):
        exec(next(cell for cell in cells if "def sherpaan_delete_unknown_lines(" in cell), namespace)
        lines, orders = namespace["sherpaan_delete_unknown_lines"](bo_lines, buy_orders)
    return bo_lines, buy_orders, lines, orders


class SherpaanDeleteUnknownLines(unittest.TestCase):
    def test_unknown_lines_are_deleted_and_an_emptied_order_is_not_sent(self):
        sherpaan, optiply = FakeSherpaan(unknown={"B"}), FakeOptiply()
        _, _, lines, orders = run(sherpaan, optiply)
        self.assertEqual(sorted(sherpaan.calls), ["A", "B", "C"])
        self.assertEqual(optiply.calls, [
            ("DELETE", "https://optiply.test/v1/buyOrderLines/101?accountId=1&couplingId=2"),
            ("DELETE", "https://optiply.test/v1/buyOrderLines/200?accountId=1&couplingId=2"),
        ])
        self.assertEqual(list(lines["id"]), ["100", "300", "301"])
        self.assertEqual(list(orders["id"]), [1, 3])

    def test_nothing_is_deleted_when_sherpaan_does_not_answer_the_check(self):
        optiply = FakeOptiply()
        bo_lines, buy_orders, lines, orders = run(FakeSherpaan(unknown={"B"}, forbidden=True), optiply)
        self.assertEqual(optiply.calls, [])
        self.assertIs(lines, bo_lines)
        self.assertIs(orders, buy_orders)

    def test_a_failed_delete_stops_deleting_but_the_unknown_lines_are_still_left_out(self):
        optiply = FakeOptiply(fail_on=1)
        _, _, lines, orders = run(FakeSherpaan(unknown={"B"}), optiply)
        self.assertEqual(len(optiply.calls), 1)
        self.assertEqual(list(lines["id"]), ["100", "300", "301"])
        self.assertEqual(list(orders["id"]), [1, 3])


if __name__ == "__main__":
    unittest.main()
