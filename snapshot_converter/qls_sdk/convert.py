"""Convert a QLS tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints under different names, keys and columns.
  pre-SDK (import/qls)            products keyed by `articleCode`, suppliers by `id`, supplier_products by
                                  `supprod_id` (<product>_|_<supplier>), buy_orders by `buyOrderId`; sell orders in
                                  `orders`, buy order lines in `orders_lines`, receipts in `receipt_lines` (QLS v1)
                                  and `receipt_lines_v2`, all keyed by `uuid`.
  SDK (import/qls-optiply-sdk)    every stream keyed by `remoteId` and compared on `concat_attributes`; sell_orders,
                                  buy_order_lines, one receipt_lines; product cost prices in qls_product_costs.
A notebook that cannot find a known row under its own key POSTs it again, duplicating the tenant's data.
The SDK notebook runs the forward conversion itself at the start of every job (`qls_convert_legacy_checkpoints`,
shared helpers), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  products, suppliers   gain `remoteId` and an empty `concat_attributes`; the products' legacy fingerprint moves
                        to `concat_attributes_legacy`. qls_product_costs is created from the products.
  supplier_products     gain `remoteId`/`concat_ids` (<product>_<supplier>), `Remote_productId`,
                        `Remote_supplierId`, `optiply_id`; `productId` and `supplierId` become the Optiply ids.
  buy_orders            `buyOrderId` becomes `remoteId`; orders in deleted_buy_orders and the unused raw `products`
                        column are dropped; closed orders get `completed`.
  sell_orders           created from `orders` minus deleted_sell_orders; buy_order_lines from `orders_lines`.
  receipt_lines         QLS v1 rows plus the rows of receipt_lines_v2, keyed by `remoteId` (= `uuid`).
  Other legacy files and columns stay.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  products              `articleCode`, `price_store`, `price_cost` and `createdAtRemote` filled on rows the SDK
                        wrote; the legacy fingerprint is back in `concat_attributes`.
  suppliers             `id` filled on rows the SDK wrote.
  supplier_products     `supprod_id` and the three `*_OP_id` columns filled on rows the SDK wrote; `productId` and
                        `supplierId` hold the QLS ids again.
  buy_orders            `buyOrderId` and `id` restored from `remoteId`.
  orders                sell orders the SDK created are added.
  orders_lines          aligned with buy_order_lines: lines the SDK created are added, lines it deleted are
                        dropped, changed quantities are taken over.
  receipt_lines         split again: receipts the SDK created go to receipt_lines_v2.
  Then the SDK-only columns and files (sell_orders, buy_order_lines, qls_product_costs) are removed, so a later
  forward run reconverts what the pre-SDK notebook adds meanwhile. Rows the SDK wrote have no legacy
  fingerprint: the pre-SDK notebook PATCHes each of them once when it next arrives. deleted_buy_orders needs no
  conversion: the SDK notebook keeps adding the cancelled orders that Optiply made, in the legacy layout.

Both directions are idempotent (a second run writes nothing).

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

SDK_COLUMNS = {
    "products": ["remoteId", "concat_attributes_legacy", "created_at", "deleted_at", "updated_at", "ignored"],
    "suppliers": ["remoteId", "concat_attributes", "created_at", "deleted_at", "updated_at"],
    "supplier_products": [
        "remoteId", "concat_ids", "concat_attributes_legacy", "Remote_productId", "Remote_supplierId", "optiply_id",
        "optiply_uuid", "status", "created_at", "deleted_at", "updated_at",
    ],
    "buy_orders": [
        "remoteId", "completed", "Remote_supplierId", "supplierId", "concat_attributes", "reference", "deleted_at",
        "expectedDeliveryDate", "updated_at", "_export_lines_pending",
    ],
    "receipt_lines": ["remoteId", "Remote_buyOrderLineId", "deleted_at", "updated_at"],
}
SDK_FILES = ["sell_orders", "buy_order_lines", "qls_product_costs"]


def id_text(values):
    """Ids as plain text ("12.0" -> "12"); missing stays missing."""
    return values.where(values.isna(), values.astype(str).str.strip().str.replace(r"\.0+$", "", regex=True))


def amount(values):
    """Money with 2 decimals; missing or above 9,999,999.99 becomes 0."""
    amounts = pd.to_numeric(values, errors="coerce").fillna(0).round(2)
    return amounts.where(amounts <= 9999999.99, 0)


def whole(values):
    """Quantities as whole units (truncated); missing counts as 0."""
    return np.trunc(pd.to_numeric(values, errors="coerce").fillna(0)).astype(int)


class Checkpoints:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, name):
        return self.directory / f"{name}.snapshot.csv"

    def header(self, name):
        return list(pd.read_csv(self.path(name), nrows=0).columns) if self.path(name).is_file() else []

    def legacy(self, name, marker):
        """True while `name` is still the pre-SDK notebook's file: it has `marker` and no `remoteId`."""
        return marker in self.header(name) and "remoteId" not in self.header(name)

    def load(self, name, ids=(), columns=None):
        frame = pd.read_csv(
            self.path(name), dtype=object, usecols=None if columns is None else lambda column: column in columns,
        )
        frame = frame.reindex(columns=columns) if columns is not None else frame
        for column in ids:
            if column in frame.columns:
                frame[column] = id_text(frame[column])
        return frame

    def save(self, name, frame):
        frame.to_csv(self.path(name), index=False)
        print(f"Converted {name} checkpoint: {len(frame)} rows")

    def optiply_ids(self, name):
        """QLS id -> Optiply id of a converted checkpoint."""
        if "remoteId" not in self.header(name):
            return {}
        ids = self.load(name, ids=("remoteId", "optiply_id"), columns=["remoteId", "optiply_id"]).dropna()
        return ids.drop_duplicates("remoteId", keep="last").set_index("remoteId")["optiply_id"]


def forward(directory):
    """Keep in step with `qls_convert_legacy_checkpoints` in import/qls-optiply-sdk/etl.ipynb."""
    files = Checkpoints(directory)
    path, header, legacy, load, save, optiply_ids = files.path, files.header, files.legacy, files.load, files.save, files.optiply_ids
    now = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")

    if legacy("products", "articleCode"):
        products = load("products", ids=("optiply_id",)).dropna(subset=["articleCode", "optiply_id"])
        products = products.drop_duplicates("articleCode", keep="last")
        products.insert(0, "remoteId", products["articleCode"])
        if not path("qls_product_costs").is_file():
            save("qls_product_costs", products.reindex(columns=["remoteId", "price_cost"]))
        products = products.rename(columns={"concat_attributes": "concat_attributes_legacy"})
        products["concat_attributes"] = None
        save("products", products)

    if legacy("suppliers", "id"):
        suppliers = load("suppliers", ids=("id", "optiply_id")).dropna(subset=["id", "optiply_id"])
        suppliers = suppliers.drop_duplicates("id", keep="last")
        suppliers.insert(0, "remoteId", suppliers["id"])
        suppliers["concat_attributes"] = None
        save("suppliers", suppliers)

    if legacy("supplier_products", "supprod_id"):
        pairs = load("supplier_products", ids=("product_OP_id", "supplier_OP_id", "supplierproduct_OP_id"))
        pairs = pairs.dropna(subset=["supprod_id", "supplierproduct_OP_id"]).drop_duplicates("supprod_id", keep="last")
        parts = pairs["supprod_id"].str.partition("_|_")
        pairs = pairs.assign(Remote_productId=parts[0], Remote_supplierId=id_text(parts[2]))
        pairs = pairs[(pairs["Remote_productId"] != "") & (pairs["Remote_supplierId"] != "")].copy()
        pairs["productId"] = pairs["product_OP_id"].fillna(pairs["Remote_productId"].map(optiply_ids("products")))
        pairs["supplierId"] = pairs["supplier_OP_id"].fillna(pairs["Remote_supplierId"].map(optiply_ids("suppliers")))
        pairs["optiply_id"] = pairs["supplierproduct_OP_id"]
        pairs["concat_ids"] = pairs["Remote_productId"] + "_" + pairs["Remote_supplierId"]
        pairs.insert(0, "remoteId", pairs["concat_ids"])
        pairs = pairs.rename(columns={"concat_attributes": "concat_attributes_legacy"})
        pairs["concat_attributes"] = None
        save("supplier_products", pairs)

    if legacy("buy_orders", "buyOrderId"):
        orders = load("buy_orders", ids=("id", "buyOrderId", "optiply_id")).drop(columns=["products"], errors="ignore")
        orders.insert(0, "remoteId", orders["buyOrderId"].fillna(orders["id"]))
        orders = orders.drop(columns=["buyOrderId"]).dropna(subset=["remoteId", "optiply_id"])
        orders = orders.drop_duplicates("remoteId", keep="last")
        if path("deleted_buy_orders").is_file():
            deleted = load("deleted_buy_orders", ids=("buyOrderId",), columns=["buyOrderId"])
            orders = orders[~orders["remoteId"].isin(deleted["buyOrderId"])].copy()
        closed = orders["status"].isin(["archived", "completed"]) if "status" in orders.columns else False
        orders["completed"] = np.where(closed, now, None)
        orders["Remote_supplierId"] = None
        orders["supplierId"] = None
        orders["concat_attributes"] = None
        save("buy_orders", orders)

    if path("orders").is_file() and not path("sell_orders").is_file():
        orders = load("orders", ids=("optiply_id",), columns=["id", "optiply_id"]).dropna()
        if path("deleted_sell_orders").is_file():
            deleted = load("deleted_sell_orders", columns=["id"])
            orders = orders[~orders["id"].isin(deleted["id"])]
        orders = orders.rename(columns={"id": "remoteId"}).drop_duplicates("remoteId", keep="last")
        save("sell_orders", orders)

    if path("orders_lines").is_file() and not path("buy_order_lines").is_file():
        lines = load(
            "orders_lines", ids=("id", "buyOrderId", "optiply_id", "product_optiply_id"),
            columns=["id", "buyOrderId", "articleCode", "quantity", "price_cost", "product_optiply_id", "optiply_id"],
        ).dropna(subset=["id", "buyOrderId", "optiply_id"]).drop_duplicates("id", keep="last")
        quantity = whole(lines["quantity"])
        lines = pd.DataFrame({
            "remoteId": lines["id"],
            "Remote_buyOrderId": lines["buyOrderId"],
            "buyOrderId": lines["buyOrderId"].map(optiply_ids("buy_orders")),
            "Remote_productId": lines["articleCode"],
            "productId": lines["product_optiply_id"],
            "quantity": quantity,
            "subtotalValue": (quantity * amount(lines["price_cost"])).round(2),
            "concat_attributes": None,
            "optiply_id": lines["optiply_id"],
        })
        save("buy_order_lines", lines.dropna(subset=["buyOrderId"]))

    if "remoteId" not in header("receipt_lines") and (path("receipt_lines").is_file() or path("receipt_lines_v2").is_file()):
        receipts = pd.concat(
            [load(name, ids=("optiply_id",)) for name in ("receipt_lines", "receipt_lines_v2") if path(name).is_file()],
            ignore_index=True,
        )
        receipts = receipts.reindex(columns=receipts.columns.union(["uuid", "optiply_id", "quantity"], sort=False))
        receipts = receipts.dropna(subset=["uuid", "optiply_id"]).drop_duplicates("uuid", keep="last")
        receipts.insert(0, "remoteId", receipts["uuid"])
        save("receipt_lines", receipts)


def reverse(directory):
    files = Checkpoints(directory)
    path, header, load, save = files.path, files.header, files.load, files.save

    def fill(frame, column, values):
        """`column` of the legacy layout, kept where the pre-SDK notebook wrote it."""
        frame[column] = frame[column].fillna(values) if column in frame.columns else values

    costs = {}
    if path("qls_product_costs").is_file():
        costs = load("qls_product_costs").drop_duplicates("remoteId", keep="last").set_index("remoteId")["price_cost"]

    if "remoteId" in header("products"):
        products = load("products")
        fill(products, "articleCode", products["remoteId"])
        # The pre-SDK notebook sends `price_store` as the price of a product that arrives with a stock change only.
        fill(products, "price_store", products["price"])
        fill(products, "price_cost", products["remoteId"].map(costs))
        if "created_at" in products.columns:
            fill(products, "createdAtRemote", products["created_at"])
        products["concat_attributes"] = products.get("concat_attributes_legacy")
        save("products", products.drop(columns=SDK_COLUMNS["products"], errors="ignore"))

    if "remoteId" in header("suppliers"):
        suppliers = load("suppliers")
        fill(suppliers, "id", suppliers["remoteId"])
        save("suppliers", suppliers.drop(columns=SDK_COLUMNS["suppliers"], errors="ignore"))

    if "remoteId" in header("supplier_products"):
        pairs = load("supplier_products")
        fill(pairs, "supprod_id", pairs["Remote_productId"] + "_|_" + pairs["Remote_supplierId"])
        fill(pairs, "product_OP_id", pairs["productId"])
        fill(pairs, "supplier_OP_id", pairs["supplierId"])
        fill(pairs, "supplierproduct_OP_id", pairs["optiply_id"])
        if "optiply_uuid" in pairs.columns:
            fill(pairs, "supplierproduct_OP_uuid", pairs["optiply_uuid"])
        pairs["productId"], pairs["supplierId"] = pairs["Remote_productId"], pairs["Remote_supplierId"]
        pairs["concat_attributes"] = pairs.get("concat_attributes_legacy")
        save("supplier_products", pairs.drop(columns=SDK_COLUMNS["supplier_products"], errors="ignore"))

    if "remoteId" in header("buy_orders"):
        orders = load("buy_orders")
        orders["buyOrderId"] = orders["remoteId"]
        fill(orders, "id", orders["remoteId"])
        if "reference" in orders.columns:
            fill(orders, "customer_reference", orders["reference"])
        save("buy_orders", orders.drop(columns=SDK_COLUMNS["buy_orders"], errors="ignore"))

    if path("sell_orders").is_file():
        created = load("sell_orders").rename(columns={"remoteId": "id"})
        legacy = load("orders") if path("orders").is_file() else pd.DataFrame(columns=["id"], dtype=object)
        created = created[~created["id"].isin(legacy["id"])]
        if not created.empty:
            save("orders", pd.concat([legacy, created], ignore_index=True))

    if path("buy_order_lines").is_file():
        current = load("buy_order_lines", ids=("remoteId", "Remote_buyOrderId", "optiply_id", "productId"))
        current = current.dropna(subset=["remoteId", "optiply_id"]).drop_duplicates("remoteId", keep="last").set_index("remoteId")
        legacy = pd.DataFrame(columns=["id", "quantity"], dtype=object)
        if path("orders_lines").is_file():
            legacy = load("orders_lines", ids=("id", "buyOrderId", "optiply_id"))
        kept = legacy[legacy["id"].isin(current.index)].copy()
        kept["quantity"] = whole(kept["id"].map(current["quantity"]))
        created = current[~current.index.isin(legacy["id"])].reset_index()
        created = pd.DataFrame({
            "id": created["remoteId"],
            "buyOrderId": created["Remote_buyOrderId"],
            "articleCode": created["Remote_productId"],
            "quantity": whole(created["quantity"]),
            "product_optiply_id": created["productId"],
            "price_cost": created["Remote_productId"].map(costs),
            "optiply_id": created["optiply_id"],
        })
        save("orders_lines", pd.concat([kept, created], ignore_index=True))

    if "remoteId" in header("receipt_lines"):
        receipts = load("receipt_lines")
        fill(receipts, "uuid", receipts["remoteId"])
        v2 = load("receipt_lines_v2") if path("receipt_lines_v2").is_file() else pd.DataFrame(columns=["uuid"], dtype=object)
        # The pre-SDK notebook only writes QLS v2 receipts; every receipt the SDK created is one.
        created = receipts[receipts["uuid"].str.contains("_|_", regex=False) & ~receipts["uuid"].isin(v2["uuid"])].copy()
        if "Remote_buyOrderLineId" in created.columns:
            fill(created, "id", created["Remote_buyOrderLineId"])
        created = created.drop(columns=SDK_COLUMNS["receipt_lines"], errors="ignore")
        if not created.empty:
            save("receipt_lines_v2", pd.concat([v2, created], ignore_index=True))
        receipts = receipts[~receipts["uuid"].str.contains("_|_", regex=False)]
        save("receipt_lines", receipts.drop(columns=SDK_COLUMNS["receipt_lines"], errors="ignore"))

    for name in SDK_FILES:
        if path(name).is_file():
            path(name).unlink()
            print(f"Removed {name} checkpoint")


def main():
    arguments = [argument for argument in sys.argv[1:] if argument != "--reverse"]
    if len(arguments) != 1 or not Path(arguments[0]).is_dir():
        sys.exit(__doc__)
    (reverse if "--reverse" in sys.argv[1:] else forward)(Path(arguments[0]))


if __name__ == "__main__":
    main()
