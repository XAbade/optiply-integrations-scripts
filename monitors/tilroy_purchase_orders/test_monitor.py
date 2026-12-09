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
        self.assertEqual(m.scope_of_order(order("1", "open", [], warehouse=199), SHOP_NUMBERS, SHOP_IDS), (False, "for warehouse 199 (not a configured shop)"))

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
        self.assertEqual(result.issues, {"extra_lines": 2, "missing_lines": 1})

    def test_ambiguous_mapping_is_unknown(self):
        result = self.run_open([line("a", "open", 1)], [bol(11, "a", 1), bol(12, "a", 1)], {})
        self.assertEqual(result.verdict, "unknown")

    def test_no_buy_order_is_mismatch(self):
        result = m.OrderResult("x", "PO-x", "open", "open")
        m.check_open(order("x", "open", [line("a", "open", 1)]), result, [], SHOP_IDS, COUPLING, lambda _bo: [], {})
        self.assertEqual((result.verdict, result.findings), ("mismatch", ["no Optiply buy order"]))


class FakeOptiply:
    """Optiply products API: `fail` is raised on every request, `ignore_filter` drops filter[remoteId] like the API does for unknown filters."""

    def __init__(self, products, fail=None, ignore_filter=False):
        self.products, self.fail, self.ignore_filter, self.requests = products, fail, ignore_filter, []

    def get(self, path, params):
        self.requests.append((path, params))
        if self.fail:
            raise self.fail
        sku = params["filter[remoteId]"]
        return {"data": [p for p in self.products if self.ignore_filter or any(sku in ids for ids in p["attributes"]["remoteIdMap"].values())]}

    def list_all(self, path, params, check):
        self.requests.append((path, params))
        return list(self.products)


def product(product_id, remote, coupling=COUPLING):
    return {"id": str(product_id), "attributes": {"remoteIdMap": {coupling: [remote]}}}


class MissingSkuTests(unittest.TestCase):
    def test_few_skus_are_looked_up_one_by_one(self):
        optiply = FakeOptiply([product(1, "a"), product(2, "b", coupling="9")])
        result = m.check_missing_skus(optiply, {"a", "b", "c", ""}, COUPLING)
        self.assertEqual(result, {"lookup": "per sku", "unknown_skus": ["", "b", "c"]})  # b belongs to another coupling
        self.assertEqual(len(optiply.requests), 3)  # no request for a line without sku

    def test_many_skus_list_every_product_once(self):
        skus = {f"s{i}" for i in range(m.PRODUCT_LOOKUP_MAX + 1)}
        optiply = FakeOptiply([product(1, "s0")])
        result = m.check_missing_skus(optiply, skus, COUPLING)
        self.assertEqual((result["lookup"], result["count"], len(result["unknown_skus"]), len(optiply.requests)), ("all products", 1, m.PRODUCT_LOOKUP_MAX, 1))

    def test_exhausted_budget_or_ignored_filter_is_reported_not_raised(self):
        budget = FakeOptiply([], fail=m.MonitorError("time budget exhausted during request /v1/products"))
        self.assertEqual(m.check_missing_skus(budget, {"a"}, COUPLING), {"error": "MonitorError: time budget exhausted during request /v1/products"})
        ignored = FakeOptiply([product(1, "a"), product(2, "x")], ignore_filter=True)
        self.assertEqual(m.check_missing_skus(ignored, {"a"}, COUPLING), {"error": "MonitorError: /products ignored filter[remoteId]=a"})



class ReportTests(unittest.TestCase):
    def test_exit_codes_and_failed_render(self):
        self.assertEqual(m.exit_code({"status": "healthy"}), 0)
        self.assertEqual(m.exit_code({"status": "mismatch"}), 1)
        self.assertEqual(m.exit_code({"status": "incomplete"}), 2)
        text = m.render({"title": "T", "started": "2026-01-01T07:00:00Z", "status": "failed", "error": "boom", "coverage": {"source": {"records": 3, "expected": 9}}})
        self.assertEqual(text.splitlines(), ["**T**", "\u274c **Monitor failed - coverage unknown** \u00b7 2026-01-01 07:00 UTC (07:00 Lisbon)", "> `boom`", "3 of 9 Tilroy purchase orders were read before the failure."])
        self.assertEqual(m.exit_code({"status": "failed"}), 2)

    def test_grouped_summary(self):
        def row(number, kind, verdict, issues, lines_source=0, findings=(), unknown_sku=0):
            return {"tilroyId": "t" + number, "number": number, "status": "open", "kind": kind, "verdict": verdict, "buyOrderId": "1", "linesSource": lines_source, "linesOptiply": 0, "findings": list(findings), "issues": issues, "missingUnknownSku": unknown_sku}

        report = {
            "title": "T",
            "finished": "2026-07-01T07:05:00Z",
            "status": "incomplete",
            "coverage": {"source": {"records": 1200, "expected": 1200, "pages": 12}, "optiply": {"buy_orders": 900, "receipt_lines": 15464}},
            "exclusions": {"cancelled in Tilroy": 95, "for warehouse 199 (not a configured shop)": 1},
            "counts": {"checked": 5, "closed": 2, "open": 3, "ok": 1, "mismatch": 3, "unknown": 1},
            "products": {"count": 20000, "unknown_skus": ["s1", "s2", "s3"]},
            "orders": [
                row("PO-1", "closed", "ok", {}),
                row("PO-2", "closed", "mismatch", {"not_completed": 1}),
                row("PO-3", "open", "mismatch", {"missing_lines": 2, "received_qty": 1}, 12, unknown_sku=2),
                row("PO-4", "open", "mismatch", {"missing_lines": 10}, 10, unknown_sku=7),
                row("PO-5", "open", "unknown", {"unchecked": 1}, 0, ["unsupported status 'weird'"]),
            ],
        }
        self.assertEqual(
            m.render(report).splitlines(),
            [
                "**T**",
                "\u2753 **1 of 5 purchase orders could not be checked**, 3 out of sync \u00b7 2026-07-01 07:05 UTC (08:05 Lisbon)",
                "",
                "**Coverage**",
                "\u2022 Read everything: 1,200 Tilroy purchase orders (12 pages), 900 Optiply buy orders, 15,464 receipt lines",
                "\u2022 Not compared: 95 cancelled in Tilroy, 1 for warehouse 199 (not a configured shop)",
                "\u2022 Delivered orders: 2 \u2192 1 completed in Optiply \u2705, 1 not \u274c",
                "\u2022 Open orders: 3 \u2192 0 in sync \u2705, 3 not \u274c",
                "",
                "**What is wrong**",
                "\u2022 **Delivered in Tilroy but not completed in Optiply** \u2014 1 order",
                "> `PO-2`",
                "\u2022 **Tilroy order lines missing in Optiply** \u2014 2 orders, 12 lines; 9 of them reference SKUs that are not Optiply products (3 SKUs)",
                "> `PO-4` 10/10 \u00b7 `PO-3` 2/12",
                "\u2022 **Received quantity differs from Optiply receipts** \u2014 1 order, 1 line",
                "> `PO-3` 1/12",
                "\u2022 **Could not be checked (ambiguous or incomplete data)** \u2014 1 order",
                "> `PO-5` unsupported status 'weird'",
                "_n/m = affected lines / order lines. Line ids, buy order line ids and quantities are in the retained JSON report._",
            ],
        )

    def test_unchecked_skus_keep_the_order_verdicts(self):
        orders = [{"tilroyId": "t1", "number": "PO-1", "status": "open", "kind": "open", "verdict": "mismatch", "buyOrderId": "1", "linesSource": 4, "linesOptiply": 1, "findings": [], "issues": {"missing_lines": 3}, "missingUnknownSku": 0}]
        report = {"title": "T", "finished": "2026-01-01T07:25:00Z", "status": "mismatch", "coverage": {"source": {"records": 1, "expected": 1, "pages": 1}, "optiply": {"buy_orders": 1, "receipt_lines": 0}}, "exclusions": {}, "counts": {"checked": 1, "closed": 0, "open": 1, "ok": 0, "mismatch": 1, "unknown": 0}, "products": {"error": "MonitorError: time budget exhausted during request /v1/products"}, "orders": orders}
        lines = m.render(report).splitlines()
        self.assertEqual(lines[1], "\u26a0\ufe0f **1 of 1 purchase orders out of sync** \u00b7 2026-01-01 07:25 UTC (07:25 Lisbon)")
        self.assertIn("\u2022 **Tilroy order lines missing in Optiply** \u2014 1 order, 3 lines; could not check whether their SKUs are Optiply products (`MonitorError: time budget exhausted during request /v1/products`)", lines)

    def test_healthy_summary_has_no_problem_section(self):
        report = {"title": "T", "finished": "2026-01-01T07:05:00Z", "status": "healthy", "coverage": {"source": {"records": 3, "expected": 3, "pages": 1}, "optiply": {"buy_orders": 3, "receipt_lines": 0}}, "exclusions": {}, "counts": {"checked": 3, "closed": 3, "open": 0, "ok": 3, "mismatch": 0, "unknown": 0}, "orders": []}
        self.assertEqual(m.render(report).splitlines()[1], "\u2705 **All 3 purchase orders in sync** \u00b7 2026-01-01 07:05 UTC (07:05 Lisbon)")
        self.assertNotIn("What is wrong", m.render(report))

    def test_long_lists_are_chunked_and_capped(self):
        orders = [{"tilroyId": f"t{i}", "number": f"PO-{i:03d}", "status": "open", "kind": "open", "verdict": "mismatch", "buyOrderId": "1", "linesSource": 5, "linesOptiply": 0, "findings": [], "issues": {"extra_lines": 1}} for i in range(30)]
        report = {"title": "T", "finished": "2026-01-01T07:05:00Z", "status": "mismatch", "coverage": {"source": {"records": 30, "expected": 30, "pages": 1}, "optiply": {"buy_orders": 30, "receipt_lines": 0}}, "exclusions": {}, "counts": {"checked": 30, "closed": 0, "open": 30, "ok": 0, "mismatch": 30, "unknown": 0}, "orders": orders}
        rows = [l for l in m.render(report).splitlines() if l.startswith("> ")]
        self.assertEqual(len(rows), 5)  # 25 listed + "+5 more" = 26 labels in rows of 6
        self.assertTrue(all(len(r.split(" \u00b7 ")) <= 6 for r in rows))
        self.assertTrue(rows[-1].endswith("_+5 more_"))


if __name__ == "__main__":
    unittest.main()
