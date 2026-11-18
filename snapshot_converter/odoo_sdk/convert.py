"""Convert an Odoo tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints under different names and columns.
  pre-SDK (import/Odoo)            sellOrders, buyOrderLines, composed_products; products carry `templateId`,
                                   `unit` and `mergedinfo`; supplier_products carry the Odoo price row
                                   (`product_id`, `startDate`, `endDate`, `deliveryTime`, ...).
  SDK (import/Odoo-optiply-sdk)    sell_orders, buy_order_lines, product_compositions; every stream compares on
                                   `concat_attributes`; product facts live in prod_spInfo and the Odoo price rows
                                   in odoo_supplier_info.
A notebook that cannot find a known row under its own name POSTs it again, duplicating the tenant's data.
The SDK notebook runs the forward conversion itself at the start of every job (`odoo_convert_legacy_checkpoints`,
shared helpers), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  prod_spInfo           gains `templateId` and `unit` from the products checkpoint.
  odoo_supplier_info    created from the supplier_products checkpoint: one Odoo price row per supplier and product.
  products, suppliers, supplier_products, buy_orders
                        ids as plain integer text; an empty `concat_attributes` column (and `concat_ids` on
                        supplier_products), so the first SDK run PATCHes each known row once when it arrives.
  sell_orders           created from sellOrders; buy_order_lines from buyOrderLines; product_compositions from
                        composed_products. An existing one is never touched.
  Legacy files and columns stay.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  products              `templateId`, `unit` and `createdAtRemote` filled on rows the SDK wrote.
  supplier_products     `product_id`, the Odoo price row and `templateId` filled on rows the SDK wrote.
  receipt_lines         `ocurred`, `BOL_remoteId` and `BOL_optiplyId` filled on rows the SDK wrote.
  sellOrders, buyOrderLines, composed_products
                        aligned with the SDK's checkpoint: rows the SDK created are added, rows it deleted are
                        dropped, values it changed are taken over.
  Then the SDK-only columns and files (sell_orders, buy_order_lines, product_compositions, odoo_supplier_info)
  are removed, so a later forward run reconverts what the pre-SDK notebook adds meanwhile. Rows the SDK wrote
  have no `mergedinfo`: the pre-SDK notebook PATCHes each of them once when it next arrives.

Both directions are idempotent (a second run writes nothing).

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

SUPPLIER_INFO_COLUMNS = [
    "key", "supplierId", "productId", "startDate", "endDate", "price",
    "minimumPurchaseQuantity", "deliveryTime", "skuCode", "unit",
]
SDK_COLUMNS = {
    "products": ["concat_attributes", "created_at", "deleted_at", "updated_at", "optiply_uuid"],
    "suppliers": ["concat_attributes", "created_at", "deleted_at", "updated_at", "optiply_uuid"],
    "supplier_products": [
        "concat_attributes", "concat_ids", "Remote_productId", "Remote_supplierId", "deleted_at",
        "created_at", "updated_at", "productId", "optiply_uuid",
    ],
    "buy_orders": ["concat_attributes", "Remote_supplierId", "placedsource", "deleted_at", "updated_at", "optiply_uuid"],
    "receipt_lines": ["Remote_buyOrderLineId", "occurred", "deleted_at", "updated_at", "buyOrderLineId", "optiply_uuid"],
}
SDK_FILES = ["sell_orders", "buy_order_lines", "product_compositions", "odoo_supplier_info"]


def id_text(values):
    return values.where(values.isna(), values.astype(str).str.strip().str.replace(r"\.0+$", "", regex=True))


def whole(values):
    return np.trunc(pd.to_numeric(values, errors="coerce"))


class Checkpoints:
    def __init__(self, directory):
        self.directory = directory

    def path(self, name):
        return self.directory / f"{name}.snapshot.csv"

    def exists(self, name):
        return self.path(name).is_file() or (self.directory / f"{name}.snapshot.parquet").is_file()

    def header(self, name):
        return list(pd.read_csv(self.path(name), nrows=0).columns) if self.path(name).is_file() else []

    def load(self, name, ids=()):
        frame = pd.read_csv(self.path(name), dtype=object)
        for column in ids:
            if column in frame.columns:
                frame[column] = id_text(frame[column])
        return frame

    def save(self, name, frame):
        frame.to_csv(self.path(name), index=False)
        print(f"{name}: {len(frame)} rows written")

    def remote_of(self, name):
        """Remote id by Optiply id."""
        known = self.load(name, ids=("remoteId", "optiply_id")).dropna(subset=["remoteId", "optiply_id"])
        return known.drop_duplicates("optiply_id", keep="last").set_index("optiply_id")["remoteId"]


def forward(directory):
    """Keep in step with `odoo_convert_legacy_checkpoints` in import/Odoo-optiply-sdk/etl.ipynb."""
    files = Checkpoints(directory)
    path, exists, header, load, save, remote_of = files.path, files.exists, files.header, files.load, files.save, files.remote_of

    products_legacy = "templateId" in header("products")
    if products_legacy and "templateId" not in header("prod_spInfo"):
        products = load("products", ids=("remoteId", "optiply_id", "templateId"))
        info = load("prod_spInfo", ids=("remoteId",)) if path("prod_spInfo").is_file() else products[["remoteId", "name", "optiply_id"]].copy()
        extra = products.drop_duplicates("remoteId", keep="last").set_index("remoteId")
        info["templateId"] = info["remoteId"].map(extra["templateId"])
        info["unit"] = info["remoteId"].map(extra["unit"]) if "unit" in extra.columns else None
        save("prod_spInfo", info)

    if "product_id" in header("supplier_products") and not exists("odoo_supplier_info") and path("products").is_file() and path("suppliers").is_file():
        legacy = load("supplier_products", ids=("supplierId", "product_id"))
        seed = pd.DataFrame({
            "supplierId": legacy["supplierId"].map(remote_of("suppliers")),
            "productId": legacy["product_id"].map(remote_of("products")),
        })
        for column in SUPPLIER_INFO_COLUMNS[3:]:
            seed[column] = legacy[column] if column in legacy.columns else None
        seed = seed.dropna(subset=["supplierId", "productId"])
        seed.insert(0, "key", seed["supplierId"] + "_" + seed["productId"])
        save("odoo_supplier_info", seed.drop_duplicates("key", keep="last"))

    for name, ids in (
        ("products", ("remoteId", "optiply_id")),
        ("suppliers", ("remoteId", "optiply_id")),
        ("supplier_products", ("remoteId", "supplierId", "optiply_id")),
        ("buy_orders", ("remoteId", "supplierId", "optiply_id")),
    ):
        columns = header(name)
        if columns and "concat_attributes" not in columns:
            frame = load(name, ids=ids)
            frame["concat_attributes"] = None
            if name == "supplier_products":
                frame["concat_ids"] = None
            save(name, frame)

    if path("sellOrders").is_file() and not exists("sell_orders"):
        legacy = load("sellOrders", ids=("optiply_id",))[["remoteId", "optiply_id"]]
        save("sell_orders", legacy.dropna().drop_duplicates("remoteId", keep="last"))

    if path("buyOrderLines").is_file() and not exists("buy_order_lines"):
        legacy = load("buyOrderLines", ids=("remoteId", "buyOrderId", "optiply_id"))
        legacy = legacy.dropna(subset=["remoteId", "buyOrderId", "optiply_id"]).drop_duplicates("remoteId", keep="last")
        legacy["Remote_buyOrderId"] = legacy["buyOrderId"].map(remote_of("buy_orders")) if path("buy_orders").is_file() else None
        legacy["concat_attributes"] = None
        save("buy_order_lines", legacy[["remoteId", "buyOrderId", "Remote_buyOrderId", "concat_attributes", "optiply_id"]])

    if path("composed_products").is_file() and not exists("product_compositions"):
        legacy = load("composed_products", ids=("remoteId", "composedProductId", "partProductId", "optiply_id"))
        legacy = legacy.dropna(subset=["remoteId", "optiply_id"]).drop_duplicates("remoteId", keep="last")
        remote = remote_of("products") if path("products").is_file() else pd.Series(dtype=object)
        legacy["Remote_composedProductId"] = legacy["composedProductId"].map(remote)
        legacy["Remote_partProductId"] = legacy["partProductId"].map(remote)
        legacy["concat_ids"] = legacy["Remote_composedProductId"] + "_" + legacy["Remote_partProductId"]
        legacy["partQuantity"] = whole(legacy["partQuantity"]).fillna(0).astype(int)
        save("product_compositions", legacy[[
            "remoteId", "composedProductId", "partProductId", "Remote_composedProductId",
            "Remote_partProductId", "concat_ids", "partQuantity", "optiply_id",
        ]])


def align(legacy, current, columns):
    """Legacy rows the SDK still knows, with the SDK's values where it has them, plus the rows it created."""
    current = current.dropna(subset=["remoteId"]).drop_duplicates("remoteId", keep="last")
    if legacy is None:
        legacy = pd.DataFrame(columns=list(columns), dtype=object)
    legacy = legacy[legacy["remoteId"].isin(current["remoteId"])].drop_duplicates("remoteId", keep="last")
    created = current[~current["remoteId"].isin(legacy["remoteId"])]
    legacy = pd.concat([legacy, created[["remoteId"]]], ignore_index=True)
    values = current.set_index("remoteId")
    for column in columns:
        if column in values.columns:
            fresh = legacy["remoteId"].map(values[column])
            legacy[column] = fresh.where(fresh.notna(), legacy[column] if column in legacy.columns else None)
    return legacy


def reverse(directory):
    files = Checkpoints(directory)
    path, header, load, save = files.path, files.header, files.load, files.save

    info = load("prod_spInfo", ids=("remoteId", "templateId")) if "templateId" in header("prod_spInfo") else None

    if "concat_attributes" in header("products"):
        products = load("products", ids=("remoteId",))
        if info is not None:
            facts = info.drop_duplicates("remoteId", keep="last").set_index("remoteId")
            for column in ("templateId", "unit"):
                if column in products.columns:
                    products[column] = products[column].fillna(products["remoteId"].map(facts[column]))
        if "createdAtRemote" in products.columns and "created_at" in products.columns:
            products["createdAtRemote"] = products["createdAtRemote"].fillna(products["created_at"])
        save("products", products.drop(columns=SDK_COLUMNS["products"], errors="ignore"))

    if "concat_attributes" in header("suppliers"):
        save("suppliers", load("suppliers").drop(columns=SDK_COLUMNS["suppliers"], errors="ignore"))

    if "concat_attributes" in header("supplier_products"):
        rows = load("supplier_products", ids=("remoteId", "supplierId", "product_id", "productId"))
        if "product_id" not in rows.columns:
            rows["product_id"] = None
        written = rows["product_id"].isna()
        if written.any():
            rows.loc[written, "product_id"] = rows.loc[written, "remoteId"].str.split("_").str[-1]
            if path("odoo_supplier_info").is_file() and path("products").is_file() and path("suppliers").is_file():
                # The Odoo price row behind each supplier product the SDK wrote.
                key = rows["supplierId"].map(files.remote_of("suppliers")) + "_" + rows["product_id"].map(files.remote_of("products"))
                source = load("odoo_supplier_info").drop_duplicates("key", keep="last").set_index("key")
                for column in SUPPLIER_INFO_COLUMNS[3:]:
                    if column in rows.columns and column in source.columns and column != "price":
                        rows.loc[written, column] = key[written].map(source[column])
                if info is not None and "templateId" in rows.columns:
                    template = info.drop_duplicates("remoteId", keep="last").set_index("remoteId")["templateId"]
                    rows.loc[written, "templateId"] = rows.loc[written, "product_id"].map(files.remote_of("products")).map(template)
        save("supplier_products", rows.drop(columns=SDK_COLUMNS["supplier_products"], errors="ignore"))

    if "concat_attributes" in header("buy_orders"):
        save("buy_orders", load("buy_orders").drop(columns=SDK_COLUMNS["buy_orders"], errors="ignore"))

    if "occurred" in header("receipt_lines"):
        receipts = load("receipt_lines")
        for legacy_column, sdk_column in (("ocurred", "occurred"), ("BOL_remoteId", "Remote_buyOrderLineId"), ("BOL_optiplyId", "buyOrderLineId")):
            if legacy_column in receipts.columns and sdk_column in receipts.columns:
                receipts[legacy_column] = receipts[legacy_column].fillna(receipts[sdk_column])
        save("receipt_lines", receipts.drop(columns=SDK_COLUMNS["receipt_lines"], errors="ignore"))

    if path("sell_orders").is_file():
        legacy = load("sellOrders") if path("sellOrders").is_file() else None
        save("sellOrders", align(legacy, load("sell_orders"), ["remoteId", "totalValue", "placed", "optiply_id"]))

    if path("buy_order_lines").is_file():
        current = load("buy_order_lines")
        if "quantity" in current.columns:
            current["quantity"] = whole(current["quantity"]).astype("Int64").astype(object).where(current["quantity"].notna(), None)
        legacy = load("buyOrderLines") if path("buyOrderLines").is_file() else None
        save("buyOrderLines", align(legacy, current, [
            "remoteId", "buyOrderId", "productId", "quantity", "subtotalValue", "status", "expectedDeliveryDate", "optiply_id",
        ]))

    if path("product_compositions").is_file():
        legacy = load("composed_products") if path("composed_products").is_file() else None
        save("composed_products", align(legacy, load("product_compositions"), [
            "partProductId", "partQuantity", "remoteId", "bom_id", "composedProductId", "optiply_id",
        ]))

    if info is not None:
        # The flag columns stay even when empty: the pre-SDK notebook fails without the column of an enabled flag.
        save("prod_spInfo", info.drop(columns=["templateId", "unit"]))

    for name in SDK_FILES:
        if path(name).is_file():
            path(name).unlink()
            print(f"{name}: removed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] != "--reverse"):
        sys.exit(__doc__)
    target = Path(args[0])
    if not target.is_dir():
        sys.exit(f"not a directory: {target}")
    (reverse if len(args) == 2 else forward)(target)
