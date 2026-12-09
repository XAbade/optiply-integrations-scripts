"""Convert an Amazon Seller tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints under different names and columns.
  pre-SDK (import/amazon)            sell orders in `sellOrders_amazon`; second-flavour products in `products`,
                                     compared on `mergedinfo`.
  SDK (import/amazon-optiply-sdk)    sell orders in `sell_orders`; products compared on `concat_attributes`.
A notebook that cannot find a known sell order in its own file POSTs it again, duplicating the tenant's sales.
The SDK notebook runs the forward conversion itself at the start of every job (`amz_convert_legacy_checkpoints`,
shared helpers), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  sell_orders   created from `sellOrders_amazon` (remoteId, optiply_id, optiply_uuid) when it does not exist yet.
                `sellOrders_amazon` stays.
  products      a file of the pre-SDK notebook (it has `mergedinfo`) gains an empty `concat_attributes`: the SDK
                PATCHes each known product once when it next arrives. Key and name are unchanged. The notebook
                only does this for a second-flavour tenant; run this script on such a tenant's directory only.
  products_optiply (first flavour) has the same name, key and columns in both notebooks: not converted.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  sellOrders_amazon   aligned with `sell_orders`: orders the SDK created are added, orders it deleted are dropped.
                      Then `sell_orders` is removed, so a later forward run reconverts what the pre-SDK notebook
                      adds meanwhile.
  products            nothing to do: the pre-SDK notebook ignores the SDK's columns. Rows the SDK wrote have no
                      `mergedinfo`, so that notebook PATCHes each of them once when it next arrives.

Both directions are idempotent (a second run writes nothing). Checkpoints are CSV, as the tap's output is.

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import pandas as pd


class Checkpoints:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, name):
        return self.directory / f"{name}.snapshot.csv"

    def header(self, name):
        return list(pd.read_csv(self.path(name), nrows=0).columns) if self.path(name).is_file() else []

    def load(self, name):
        frame = pd.read_csv(self.path(name), dtype=object).dropna(subset=["remoteId", "optiply_id"])
        # Optiply ids as plain text: "12.0" -> "12".
        frame["optiply_id"] = frame["optiply_id"].str.replace(r"\.0+$", "", regex=True)
        return frame.drop_duplicates("remoteId", keep="last")

    def save(self, name, frame):
        frame.to_csv(self.path(name), index=False)
        print(f"Converted {name} checkpoint: {len(frame)} rows")


def forward(directory):
    """Keep in step with `amz_convert_legacy_checkpoints` in import/amazon-optiply-sdk/etl.ipynb."""
    files = Checkpoints(directory)

    if files.path("sellOrders_amazon").is_file() and not list(files.directory.glob("sell_orders.snapshot.*")):
        orders = files.load("sellOrders_amazon").reindex(columns=["remoteId", "optiply_id", "optiply_uuid"])
        files.save("sell_orders", orders)

    header = files.header("products")
    if "mergedinfo" in header and "concat_attributes" not in header:
        products = files.load("products")
        products["concat_attributes"] = None
        files.save("products", products)


def reverse(directory):
    files = Checkpoints(directory)
    if not files.path("sell_orders").is_file():
        return

    current = files.load("sell_orders")
    if files.path("sellOrders_amazon").is_file():
        legacy = pd.read_csv(files.path("sellOrders_amazon"), dtype=object)
    else:
        legacy = pd.DataFrame(columns=["remoteId", "optiply_id", "optiply_uuid"], dtype=object)
    kept = legacy[legacy["remoteId"].isin(current["remoteId"])]
    created = current[~current["remoteId"].isin(legacy["remoteId"])]
    if len(kept) != len(legacy) or not created.empty:
        files.save("sellOrders_amazon", pd.concat([kept, created], ignore_index=True))
    files.path("sell_orders").unlink()
    print("Removed sell_orders checkpoint")


def main():
    arguments = [argument for argument in sys.argv[1:] if argument != "--reverse"]
    if len(arguments) != 1 or not Path(arguments[0]).is_dir():
        sys.exit(__doc__)
    (reverse if "--reverse" in sys.argv[1:] else forward)(Path(arguments[0]))


if __name__ == "__main__":
    main()
