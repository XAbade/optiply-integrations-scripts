"""Convert a Shopify tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints under different keys.
  pre-SDK (import/shopify)        products.snapshot.csv keyed by `remoteID` (variant id), orders.snapshot.csv by `id`,
                                  vendors.snapshot.csv by `vendors`, ii_suppliers.snapshot.csv by (`remoteID`, `supplier_id`)
                                  with the variant's current pair in inventory_items.snapshot.csv.
  SDK (import/shopify_sdk)        products.snapshot.csv keyed by `remoteId` (+ `concat_attributes`), sell_orders,
                                  suppliers (`remoteId` = vendor name), supplier_products (`remoteId` = `<variant>_<vendor>`).
A notebook that cannot find a known row by its own key POSTs it again, duplicating the tenant's data.
The SDK notebook runs the forward conversion itself at the start of every job (`shop_convert_legacy_checkpoints`,
first custom zone), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  products.snapshot.csv   fill `remoteId` from `remoteID` on every row that lacks it; add an empty `concat_attributes`
                          column when absent (the first SDK run PATCHes the known products in its input once).
  sell_orders             created from orders.snapshot.csv (`remoteId`, `optiply_id`, `optiply_uuid`) when absent.
  suppliers               created from vendors.snapshot.csv when absent.
  supplier_products       created from ii_suppliers.snapshot.csv (+ vendors for the name, inventory_items for the
                          current pair's status and cost; other pairs are disabled) when absent.
  An existing SDK checkpoint is never touched. Legacy files and columns stay, so the pre-SDK notebook still runs.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  products.snapshot.csv   fill `remoteID`, `UnlimitedStock`, `createdAtRemote` on rows the SDK wrote, then drop the
                          SDK-only columns. `mergedinfo` stays empty on those rows, so the pre-SDK notebook PATCHes
                          them once when they next appear in input.
  orders.snapshot.csv     add every sell_orders row missing from it. Orders the SDK deleted stay, as the pre-SDK
                          notebook keeps the orders it deletes. sell_orders.snapshot.csv is deleted.
  vendors / ii_suppliers / inventory_items
                          add the suppliers and pairs the SDK created; a variant's enabled pair becomes its current
                          inventory_items row. suppliers and supplier_products checkpoints are deleted.
  Removing the SDK files and columns makes a later forward run reconvert the rows the pre-SDK notebook adds meanwhile.

Both directions are idempotent (a second run writes nothing). Convert a parent tenant before its subtenants,
since a subtenant reads the parent's products.

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import pandas as pd

SDK_PRODUCT_COLUMNS = ["remoteId", "concat_attributes", "unlimitedStock", "created_at", "updated_at", "deleted_at"]


def read(path):
    return pd.read_csv(path, dtype=object) if path.is_file() else None


def exists(snapshots, name):
    return (snapshots / f"{name}.snapshot.csv").is_file() or (snapshots / f"{name}.snapshot.parquet").is_file()


def forward(snapshots):
    products_path = snapshots / "products.snapshot.csv"
    products = read(products_path)
    if products is not None and "remoteID" in products.columns:
        if "remoteId" not in products.columns:
            products["remoteId"] = None
        missing = products["remoteId"].isna()
        if missing.any() or "concat_attributes" not in products.columns:
            products.loc[missing, "remoteId"] = products.loc[missing, "remoteID"]
            if "concat_attributes" not in products.columns:
                products["concat_attributes"] = None
            products.to_csv(products_path, index=False)
            print(f"products: remoteId filled on {int(missing.sum())} of {len(products)} rows")
    legacy = read(snapshots / "orders.snapshot.csv")
    if legacy is not None and not exists(snapshots, "sell_orders"):
        legacy = legacy.rename(columns={"id": "remoteId"})[["remoteId", "optiply_id", "optiply_uuid"]]
        legacy = legacy.dropna(subset=["remoteId"]).drop_duplicates("remoteId", keep="last")
        legacy.to_csv(snapshots / "sell_orders.snapshot.csv", index=False)
        print(f"sell_orders: created from orders.snapshot.csv with {len(legacy)} rows")
    vendors = read(snapshots / "vendors.snapshot.csv")
    if vendors is not None:
        vendors = vendors.dropna(subset=["vendors", "supplier_id"]).drop_duplicates("supplier_id", keep="last")
        if not exists(snapshots, "suppliers"):
            pd.DataFrame({
                "remoteId": vendors["vendors"], "name": vendors["vendors"], "optiply_id": vendors["supplier_id"],
                "concat_attributes": None,
            }).drop_duplicates("remoteId", keep="last").to_csv(snapshots / "suppliers.snapshot.csv", index=False)
            print(f"suppliers: created from vendors.snapshot.csv with {len(vendors)} rows")
        pairs = read(snapshots / "ii_suppliers.snapshot.csv")
        if pairs is not None and not exists(snapshots, "supplier_products"):
            current = read(snapshots / "inventory_items.snapshot.csv")
            current = current if current is not None else pd.DataFrame(columns=["supplier_product_id", "mergedinfo", "cost"])
            current = current.dropna(subset=["supplier_product_id"]).drop_duplicates("supplier_product_id", keep="last")
            current = current.set_index("supplier_product_id")
            current_status = current["mergedinfo"].str.split("_|_", regex=False).str[-1]
            pairs = pairs.assign(vendor=pairs["supplier_id"].map(vendors.set_index("supplier_id")["vendors"]))
            unkeyed = pairs["vendor"].isna() | pairs["remoteID"].isna() | pairs["supplier_product_id"].isna()
            if unkeyed.any():
                print(f"ii_suppliers: {int(unkeyed.sum())} rows without a known vendor are not converted")
            pairs = pairs[~unkeyed]
            pair_ids = pairs["remoteID"] + "_" + pairs["vendor"]
            pd.DataFrame({
                "remoteId": pair_ids,
                "Remote_productId": pairs["remoteID"],
                "Remote_supplierId": pairs["vendor"],
                "concat_ids": pair_ids,
                "status": pairs["supplier_product_id"].map(current_status).fillna("disabled"),
                "price": pairs["supplier_product_id"].map(current["cost"]),
                "supplierId": pairs["supplier_id"],
                "optiply_id": pairs["supplier_product_id"],
                "concat_attributes": None,
            }).drop_duplicates("remoteId", keep="last").to_csv(snapshots / "supplier_products.snapshot.csv", index=False)
            print(f"supplier_products: created from ii_suppliers.snapshot.csv with {len(pairs)} rows")
    products = read(products_path)
    if products is not None and ("remoteId" not in products.columns or products["remoteId"].isna().any()):
        sys.exit("products.snapshot.csv has rows without remoteId and no remoteID to fill them")


def reverse(snapshots):
    products_path = snapshots / "products.snapshot.csv"
    products = read(products_path)
    if products is not None and "remoteId" in products.columns:
        for column in ("remoteID", "UnlimitedStock", "createdAtRemote"):
            if column not in products.columns:
                products[column] = None
        products["remoteID"] = products["remoteID"].fillna(products["remoteId"])
        if "unlimitedStock" in products.columns:
            products["UnlimitedStock"] = products["UnlimitedStock"].fillna(products["unlimitedStock"])
        if "created_at" in products.columns:
            products["createdAtRemote"] = products["createdAtRemote"].fillna(products["created_at"].str[:19] + "Z")
        products.drop(columns=SDK_PRODUCT_COLUMNS, errors="ignore").to_csv(products_path, index=False)
        print(f"products: legacy columns filled on {len(products)} rows")

    sell_orders = read(snapshots / "sell_orders.snapshot.csv")
    if sell_orders is not None:
        orders_path = snapshots / "orders.snapshot.csv"
        orders = read(orders_path)
        created = sell_orders.rename(columns={"remoteId": "id"})[["id", "optiply_id", "optiply_uuid"]]
        if orders is not None:
            created = created[~created["id"].isin(orders["id"])]
            created = pd.concat([orders, created], ignore_index=True)
        created.to_csv(orders_path, index=False)
        (snapshots / "sell_orders.snapshot.csv").unlink()
        print(f"orders: {len(created)} rows, sell_orders.snapshot.csv removed")

    suppliers = read(snapshots / "suppliers.snapshot.csv")
    if suppliers is not None:
        vendors_path = snapshots / "vendors.snapshot.csv"
        vendors = read(vendors_path)
        created = pd.DataFrame({"vendors": suppliers["remoteId"], "supplier_id": suppliers["optiply_id"]})
        if vendors is not None:
            created = pd.concat([vendors, created[~created["vendors"].isin(vendors["vendors"])]], ignore_index=True)
        created.to_csv(vendors_path, index=False)
        (snapshots / "suppliers.snapshot.csv").unlink()
        print(f"vendors: {len(created)} rows, suppliers.snapshot.csv removed")

    pairs = read(snapshots / "supplier_products.snapshot.csv")
    if pairs is not None:
        pairs = pairs.dropna(subset=["optiply_id"])
        known = pd.DataFrame({
            "remoteID": pairs["Remote_productId"], "supplier_id": pairs["supplierId"], "supplier_product_id": pairs["optiply_id"],
        })
        ii_path = snapshots / "ii_suppliers.snapshot.csv"
        legacy = read(ii_path)
        if legacy is not None:
            key = legacy["remoteID"] + "_" + legacy["supplier_id"]
            known = pd.concat([legacy[~key.isin(known["remoteID"] + "_" + known["supplier_id"])], known], ignore_index=True)
        known.to_csv(ii_path, index=False)
        enabled = pairs[pairs["status"] != "disabled"].drop_duplicates("Remote_productId", keep="last")
        items = read(products_path) if products is not None else None
        item_ids = items.drop_duplicates("remoteID").set_index("remoteID")["inventory_item_id"] if items is not None else pd.Series(dtype=object)
        current = pd.DataFrame({
            "id": enabled["Remote_productId"].map(item_ids),
            "cost": enabled["price"],
            "supplier_id": enabled["supplierId"],
            "supplier_product_id": enabled["optiply_id"],
            "remoteID": enabled["Remote_productId"],
            "mergedinfo": None,
        })
        items_path = snapshots / "inventory_items.snapshot.csv"
        legacy = read(items_path)
        if legacy is not None:
            current = pd.concat([legacy[~legacy["remoteID"].isin(current["remoteID"])], current], ignore_index=True)
        current.to_csv(items_path, index=False)
        (snapshots / "supplier_products.snapshot.csv").unlink()
        print(f"ii_suppliers: {len(known)} rows, inventory_items: {len(current)} rows, supplier_products.snapshot.csv removed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] != "--reverse"):
        sys.exit(__doc__)
    directory = Path(args[0])
    if not directory.is_dir():
        sys.exit(f"not a directory: {directory}")
    (reverse if len(args) == 2 else forward)(directory)
