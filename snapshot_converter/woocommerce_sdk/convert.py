"""Rollback helper: make a WooCommerce tenant's SDK checkpoints readable by the pre-SDK notebook again.

Why it exists: the two notebooks keep the same checkpoints under different keys.
  pre-SDK (import/woocommerce)            products.snapshot.csv keyed by `articleCode`,
                                          orders.snapshot.csv keyed by `id`.
  SDK (import/woocommerce-optiply-sdk)    products.snapshot.csv keyed by `remoteId` (+ `concat_attributes`),
                                          sell_orders.snapshot.csv keyed by `remoteId`.
A notebook that cannot find a known row by its own key POSTs it again, duplicating the tenant's data.

How the two directions work:
  cutover   done by the SDK notebook itself (first custom zone, `woo_convert_legacy_checkpoints`): when
            products.snapshot.csv has no `remoteId`, it copies `articleCode` into `remoteId`; when there is
            no sell_orders.snapshot.csv, it builds one from orders.snapshot.csv. Legacy columns and files stay.
  rollback  this script. It treats `remoteId` and sell_orders.snapshot.csv as the "SDK form" markers:
  products.snapshot.csv  fill `articleCode`, `date_created_gmt`, `date_modified_gmt` on rows the SDK created,
                         then drop `remoteId` and `concat_attributes`.
  orders.snapshot.csv    add every sell_orders checkpoint row missing from it, and drop orders the SDK
                         deleted (absent from sell_orders.snapshot.csv); then sell_orders.snapshot.csv is deleted.

Removing the markers matters: afterwards the checkpoints are fully legacy again, so the next SDK cutover
reconverts them, including the rows the pre-SDK notebook added meanwhile (with the markers left in place
the SDK notebook would skip conversion and re-POST those rows). Idempotent: a second run finds no markers
and changes nothing.

Run it on the tenant's snapshots directory before redeploying the pre-SDK notebook (a subtenant's parent
first, since the subtenant reads the parent's products).

Usage: python3 convert.py <snapshots-dir>
"""

import sys
from pathlib import Path

import pandas as pd


def read(path):
    return pd.read_csv(path, dtype=object) if path.is_file() else None


def reverse(snapshots):
    products_path = snapshots / "products.snapshot.csv"
    products = read(products_path)
    if products is not None and "remoteId" in products.columns:
        # Columns the legacy notebook reads unconditionally.
        for column in ("articleCode", "date_created_gmt", "date_modified_gmt"):
            if column not in products.columns:
                products[column] = None
        products["articleCode"] = products["articleCode"].fillna(products["remoteId"])
        if "created_at" in products.columns:
            products["date_created_gmt"] = products["date_created_gmt"].fillna(products["created_at"].str[:19])
        products.drop(columns=["remoteId", "concat_attributes"], errors="ignore").to_csv(products_path, index=False)
        print(f"products: filled articleCode/date_created_gmt on {len(products)} rows")

    orders_path = snapshots / "orders.snapshot.csv"
    sell_orders = read(snapshots / "sell_orders.snapshot.csv")
    if sell_orders is not None:
        orders = read(orders_path)
        current = sell_orders.rename(columns={"remoteId": "id"})[["id", "optiply_id", "optiply_uuid"]]
        if orders is None:
            orders = current
        else:
            # Keep legacy rows the SDK still knows (drops SDK deletions), then append the orders the SDK created.
            orders = orders[orders["id"].isin(current["id"])]
            orders = pd.concat([orders, current[~current["id"].isin(orders["id"])]], ignore_index=True)
        orders.to_csv(orders_path, index=False)
        (snapshots / "sell_orders.snapshot.csv").unlink()
        print(f"orders: {len(orders)} rows aligned with sell_orders.snapshot.csv, which is removed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    directory = Path(sys.argv[1])
    if not directory.is_dir():
        sys.exit(f"not a directory: {directory}")
    reverse(directory)
