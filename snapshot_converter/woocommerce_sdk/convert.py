"""Convert a WooCommerce tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints under different keys.
  pre-SDK (import/woocommerce)            products.snapshot.csv keyed by `articleCode`,
                                          orders.snapshot.csv keyed by `id`.
  SDK (import/woocommerce-optiply-sdk)    products.snapshot.csv keyed by `remoteId` (+ `concat_attributes`),
                                          sell_orders.snapshot.csv keyed by `remoteId`.
A notebook that cannot find a known row by its own key POSTs it again, duplicating the tenant's data.
The SDK notebook runs the forward conversion itself at the start of every job (`woo_convert_legacy_checkpoints`,
first custom zone), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  products.snapshot.csv  fill `remoteId` from `articleCode` on every row that lacks it; add an empty
                         `concat_attributes` column when absent (the first SDK run PATCHes known products once).
  orders.snapshot.csv    when sell_orders.snapshot.csv does not exist yet, create it from orders.snapshot.csv
                         (`remoteId`, `optiply_id`, `optiply_uuid`). An existing one is never touched, so
                         orders the SDK deleted are not brought back.
  Legacy files and columns stay, so the pre-SDK notebook still runs on the same directory.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  products.snapshot.csv  fill `articleCode`, `date_created_gmt`, `date_modified_gmt` on rows the SDK created,
                         then drop `remoteId` and `concat_attributes`.
  orders.snapshot.csv    add every sell_orders checkpoint row missing from it, and drop orders the SDK
                         deleted (absent from sell_orders.snapshot.csv); then sell_orders.snapshot.csv is deleted.
  Removing the SDK files and columns makes a later forward run reconvert the rows the pre-SDK notebook
  adds meanwhile.

Both directions are idempotent (a second run writes nothing) and touch only products.snapshot.csv,
orders.snapshot.csv, and sell_orders.snapshot.csv. Convert a parent tenant before its subtenants,
since a subtenant reads the parent's products.

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import pandas as pd


def read(path):
    return pd.read_csv(path, dtype=object) if path.is_file() else None


def forward(snapshots):
    products_path = snapshots / "products.snapshot.csv"
    products = read(products_path)
    if products is not None and "articleCode" in products.columns:
        if "remoteId" not in products.columns:
            products["remoteId"] = None
        missing = products["remoteId"].isna()
        if missing.any() or "concat_attributes" not in products.columns:
            products.loc[missing, "remoteId"] = products.loc[missing, "articleCode"]
            if "concat_attributes" not in products.columns:
                products["concat_attributes"] = None
            products.to_csv(products_path, index=False)
            print(f"products: remoteId filled on {int(missing.sum())} of {len(products)} rows")

    sell_orders_path = snapshots / "sell_orders.snapshot.csv"
    orders = read(snapshots / "orders.snapshot.csv")
    if orders is not None and not sell_orders_path.is_file() and not (snapshots / "sell_orders.snapshot.parquet").is_file():
        sell_orders = orders.rename(columns={"id": "remoteId"})[["remoteId", "optiply_id", "optiply_uuid"]]
        sell_orders = sell_orders.drop_duplicates("remoteId", keep="last")
        sell_orders.to_csv(sell_orders_path, index=False)
        print(f"sell_orders: created from orders.snapshot.csv with {len(sell_orders)} rows")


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
    args = sys.argv[1:]
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] != "--reverse"):
        sys.exit(__doc__)
    directory = Path(args[0])
    if not directory.is_dir():
        sys.exit(f"not a directory: {directory}")
    (reverse if len(args) == 2 else forward)(directory)
