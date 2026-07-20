import os
import sys
import unittest

GENERIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if GENERIC_DIR not in sys.path:
    sys.path.insert(0, GENERIC_DIR)

from utils.payloads import (
    get_product_compositions_payload,
    get_promotion_payload,
    get_promotion_product_payload,
    get_sell_order_line_payload,
    get_supplier_payload,
    get_supplier_product_payload,
    normalize_supplier_emails,
)


class PayloadModelTests(unittest.TestCase):
    def test_promotions_payloads(self):
        promotion = get_promotion_payload({
            "name": "Summer",
            "startDate": "2024-06-01T00:00:00",
            "endDate": "2024-06-30T23:59:59",
            "upliftType": "percentage",
            "upliftIncrease": 15,
            "enabled": True,
            "entireShop": False,
            "remoteId": "promo-1",
        })
        for key, value in {
            "name": "Summer",
            "startDate": "2024-06-01T00:00:00Z",
            "endDate": "2024-06-30T23:59:59Z",
            "upliftType": "percentage",
            "upliftIncrease": 15,
            "enabled": True,
            "entireShop": False,
            "remoteId": "promo-1",
        }.items():
            self.assertEqual(promotion[key], value)
        self.assertIn("remoteDataSyncedToDate", promotion)
        self.assertNotIn("startedAt", promotion)
        self.assertNotIn("endedAt", promotion)

        promo_product = get_promotion_product_payload({
            "promotionId": "10",
            "productId": "20",
            "specificUpliftType": "absolute",
            "specificUpliftIncrease": 3,
            "remoteId": "promo-product-1",
        })
        for key, value in {
            "promotionId": "10",
            "productId": "20",
            "specificUpliftType": "absolute",
            "specificUpliftIncrease": 3,
            "remoteId": "promo-product-1",
        }.items():
            self.assertEqual(promo_product[key], value)
        self.assertIn("remoteDataSyncedToDate", promo_product)

    def test_shared_optional_fields_are_retained(self):
        composition = get_product_compositions_payload({
            "composedProductId": "1", "partProductId": "2", "partQuantity": 3, "batchQuantity": 4
        })
        self.assertEqual(composition["batchQuantity"], 4)

        supplier = get_supplier_payload({"name": "Supplier", "remoteId": "s1", "currency": "EUR"})
        self.assertEqual(supplier["currency"], "EUR")

        supplier_product = get_supplier_product_payload({
            "name": "SP", "remoteId": "sp1", "productId": "p1", "supplierId": "s1",
            "costPrice": 1.2, "discountPrice": 1.1, "economicOrderQuantity": 5,
            "secondaryCurrencyPrice": 2.2, "availabilityDate": "2024-01-01T00:00:00"
        })
        self.assertEqual(supplier_product["costPrice"], 1.2)
        self.assertEqual(supplier_product["discountPrice"], 1.1)
        self.assertEqual(supplier_product["economicOrderQuantity"], 5)
        self.assertEqual(supplier_product["secondaryCurrencyPrice"], 2.2)
        self.assertIn("availabilityDate", supplier_product)

        fallback_supplier_product = get_supplier_product_payload({
            "name": "SP2", "remoteId": "sp2", "productId": "p2", "supplierId": "s2",
            "secondPrice": 3.3,
        })
        self.assertEqual(fallback_supplier_product["secondaryCurrencyPrice"], 3.3)

    def test_sell_order_line_sell_order_id_and_placed_retained(self):
        payload = get_sell_order_line_payload({
            "quantity": 1, "subtotalValue": 9.99, "productId": "p1", "sellOrderId": "so1",
            "placed": "2024-01-01T00:00:00"
        })
        self.assertEqual(payload["sellOrderId"], "so1")
        self.assertIn("placed", payload)

    def test_supplier_email_normalization(self):
        self.assertIsNone(normalize_supplier_emails(None))
        self.assertIsNone(normalize_supplier_emails(""))
        self.assertEqual(normalize_supplier_emails(" a@example.com, b@example.com ,, "), ["a@example.com", "b@example.com"])
        self.assertEqual(
            normalize_supplier_emails(["a@example.com, b@example.com", " c@example.com ", None]),
            ["a@example.com", "b@example.com", "c@example.com"],
        )
        supplier = get_supplier_payload({"name": "S", "remoteId": "s", "emails": ["a@example.com, b@example.com"]})
        self.assertEqual(supplier["emails"], ["a@example.com", "b@example.com"])


if __name__ == "__main__":
    unittest.main()
