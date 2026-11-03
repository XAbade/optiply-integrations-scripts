"""Unit tests for the pure comparison logic: python3 -m unittest monitors/tilroy_purchase_orders/test_monitor.py"""

import unittest
from decimal import Decimal

import monitor as m

COUPLING = "1651"
SHOP_IDS = {"1672", "1675"}
SHOP_NUMBERS = {20, 24}


def line(line_id, status, ordered, delivered=0, proposal=None):
    record = {"id": line_id, "status": status, "qty": {"ordered": ordered, "delivered": delivered}}
    if proposal is not None:
        record["distributionProposal"] = proposal
    return record


def order(tilroy_id, status, lines, warehouse=20):
    return {"tilroyId": tilroy_id, "number": f"PO-{tilroy_id}", "status": status, "warehouse": {"number": warehouse}, "lines": lines}


def bo(bo_id, remote, completed=None):
    return {"id": str(bo_id), "attributes": {"completed": completed, "remoteIdMap": {COUPLING: [remote]}}}


def bol(bol_id, remote, quantity, bo_id="1"):
    return {"id": str(bol_id), "attributes": {"quantity": quantity, "buyOrderId": int(bo_id), "remoteIdMap": {COUPLING: [remote] if remote else []}}}


class ScopeTests(unittest.TestCase):
    def test_warehouse_outside_configuration_is_excluded(self):
        self.assertEqual(m.scope_of_order(order("1", "open", [], warehouse=199), SHOP_NUMBERS, SHOP_IDS), (False, "warehouse 199 not configured"))

    def test_distributed_order_needs_share_for_configured_shop(self):
        shared = order("1", "open", [line("a", "open", 10, proposal=[{"shop": {"tilroyId": "1672"}, "qty": 4}])])
        unshared = order("2", "open", [line("a", "open", 10, proposal=[{"shop": {"tilroyId": "9999"}, "qty": 4}])])
        cancelled = order("3", "open", [line("a", "cancelled", 10, proposal=[{"shop": {"tilroyId": "1672"}, "qty": 4}])])
        self.assertEqual(m.scope_of_order(shared, SHOP_NUMBERS, SHOP_IDS), (True, "distribution share"))
        self.assertFalse(m.scope_of_order(unshared, SHOP_NUMBERS, SHOP_IDS)[0])
        self.assertFalse(m.scope_of_order(cancelled, SHOP_NUMBERS, SHOP_IDS)[0])


class ExpectedLineTests(unittest.TestCase):
    def test_fork_quantity_rules(self):
        lines, problems = m.expected_lines(order("1", "open", [line("a", "open", 10), line("b", "delivered", 7, 7), line("c", "cancelled", 3), line("d", "backorder", 9, 4)]), SHOP_IDS)
        self.assertEqual(problems, [])
        self.assertEqual((lines["a"].ordered, lines["a"].receipt), (Decimal(10), Decimal(0)))
        self.assertEqual((lines["b"].ordered, lines["b"].receipt), (Decimal(7), Decimal(7)))
        self.assertEqual((lines["c"].ordered, lines["c"].receipt), (Decimal(0), Decimal(0)))
        self.assertEqual((lines["d"].ordered, lines["d"].receipt), (Decimal(9), Decimal(4)))

    def test_allocation_share_keeps_decimals_and_caps_receipt(self):
        proposal = [{"shop": {"tilroyId": "1672"}, "qty": "2.5"}, {"shop": {"tilroyId": "1675"}, "qty": 1}, {"shop": {"tilroyId": "9"}, "qty": 100}]
        lines, _ = m.expected_lines(order("1", "open", [line("a", "delivered", 120, 3, proposal=proposal), line("b", "open", 5, proposal=[{"shop": {"tilroyId": "9"}, "qty": 5}])]), SHOP_IDS)
        self.assertEqual(set(lines), {"a"})
        self.assertEqual(lines["a"].ordered, Decimal("3.5"))
        self.assertEqual(lines["a"].receipt, Decimal(3))

    def test_missing_fields_are_problems(self):
        _, problems = m.expected_lines(order("1", "open", [{"id": "a", "status": "open", "qty": {}}, {"status": "open", "qty": {"ordered": 1}}]), SHOP_IDS)
        self.assertEqual(problems, ["line a lacks qty.ordered", "line without id"])


class ClosedTests(unittest.TestCase):
    def test_completed_is_ok_missing_is_mismatch_ambiguous_is_unknown(self):
        for matches, verdict in (([bo(1, "x", "2026-01-01T00:00:00Z")], "ok"), ([bo(1, "x")], "mismatch"), ([], "mismatch"), ([bo(1, "x", "t"), bo(2, "x", "t")], "unknown")):
            result = m.OrderResult("x", "PO-x", "delivered", "closed")
            m.check_closed(order("x", "delivered", []), result, matches)
            self.assertEqual(result.verdict, verdict, result.findings)


class OpenTests(unittest.TestCase):
    def run_open(self, lines, bols, receipts):
        result = m.OrderResult("x", "PO-x", "open", "open")
        m.check_open(order("x", "open", lines), result, [bo(1, "x")], SHOP_IDS, COUPLING, lambda _bo: bols, receipts)
        return result

    def test_matching_order_is_ok(self):
        result = self.run_open([line("a", "open", 10), line("b", "delivered", 4, 4)], [bol(11, "a", 10), bol(12, "b", 4)], {"12": [Decimal(4)]})
        self.assertEqual((result.verdict, result.findings), ("ok", []))

    def test_quantity_and_receipt_mismatches_are_reported_with_both_sides(self):
        result = self.run_open([line("a", "open", 10, 3), line("b", "delivered", 4, 4)], [bol(11, "a", 9), bol(12, "b", 4)], {"11": [Decimal(2)], "12": [Decimal(2), Decimal(1)]})
        self.assertEqual(result.verdict, "mismatch")
        self.assertEqual(
            result.findings,
            ["ordered a: Tilroy 10 (open) vs BOL 11 9", "delivered a: Tilroy 3 (open) vs receipts 2 on BOL 11", "delivered b: Tilroy 4 (delivered) vs receipts 3 on BOL 12"],
        )

    def test_line_identity_differences(self):
        result = self.run_open([line("a", "open", 1), line("b", "open", 1)], [bol(11, "a", 1), bol(13, "c", 1), bol(14, None, 1)], {})
        self.assertEqual(result.verdict, "mismatch")
        self.assertEqual(result.findings, ["1 BOL(s) without remoteId for coupling 1651", "lines: Tilroy 2 vs Optiply 3", "missing in Optiply: b", "extra in Optiply: c"])

    def test_ambiguous_mapping_is_unknown(self):
        result = self.run_open([line("a", "open", 1)], [bol(11, "a", 1), bol(12, "a", 1)], {})
        self.assertEqual(result.verdict, "unknown")

    def test_no_buy_order_is_mismatch(self):
        result = m.OrderResult("x", "PO-x", "open", "open")
        m.check_open(order("x", "open", [line("a", "open", 1)]), result, [], SHOP_IDS, COUPLING, lambda _bo: [], {})
        self.assertEqual((result.verdict, result.findings), ("mismatch", ["no Optiply buy order"]))


class ReportTests(unittest.TestCase):
    def test_exit_codes_and_failed_render(self):
        self.assertEqual(m.exit_code({"status": "healthy"}), 0)
        self.assertEqual(m.exit_code({"status": "mismatch"}), 1)
        self.assertEqual(m.exit_code({"status": "incomplete"}), 2)
        text = m.render({"title": "T", "started": "s", "status": "failed", "error": "boom", "coverage": {"source": {"records": 3, "expected": 9}}})
        self.assertEqual(text.splitlines(), ["T", "s - FAILED - coverage unknown", "Error: boom", "Source: 3/9 Tilroy POs enumerated before the failure"])
        self.assertEqual(m.exit_code({"status": "failed"}), 2)


if __name__ == "__main__":
    unittest.main()
