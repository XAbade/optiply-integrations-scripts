"""Convert a Tilroy tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: the two notebooks keep the same checkpoints with different column names and fingerprints.
  pre-SDK (import/tilroy)            source ids in `Tilroy_*` columns; buy orders and buy order lines have no
                                     `concat_attributes`; supplier products hold a fingerprint the SDK cannot match.
  SDK (import/tilroy-optiply-sdk)    source ids in `Remote_*` columns; every stream has `concat_attributes`.
A buy order line checkpoint without `Remote_buyOrderId` cannot be compared for deletions, and a fingerprint
that never matches PATCHes every known row.
The SDK notebook runs the forward conversion itself at the start of every job (`tilroy_convert_legacy_checkpoints`,
Custom Helpers), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  supplier_products  `Tilroy_productId`, `Tilroy_supplierId` -> `Remote_productId`, `Remote_supplierId`; the
                     pre-SDK fingerprint moves to `Tilroy_concat_attributes` and `concat_attributes` is emptied,
                     except "ForcePATCH".
  buy_orders         `Tilroy_supplierId` -> `Remote_supplierId`; an empty `concat_attributes` is added.
  buy_order_lines    `Tilroy_buyOrderId`, `Tilroy_productId` -> `Remote_buyOrderId`, `Remote_productId`; an
                     empty `concat_attributes` is added.
  The notebook then gives the SDK fingerprint to every row that is unchanged (`tilroy_adopt_unchanged`), so only
  changed rows are sent. The other checkpoints (products, suppliers, sell_orders, receipt_lines) and the
  connector snapshots (product_stocks, product_prices, export_optiply_buy_orders) are shared as they are.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  The `Remote_*` columns get their `Tilroy_*` names back. Supplier products get their pre-SDK fingerprint back
  where the SDK did not rewrite the row; a row the SDK rewrote keeps the SDK fingerprint and is PATCHed once by
  the pre-SDK notebook (every row, when the checkpoint was first written by the SDK notebook).
  `concat_attributes` is dropped from buy_orders and buy_order_lines.

Both directions are idempotent (a second run writes nothing) and touch only supplier_products.snapshot.csv,
buy_orders.snapshot.csv and buy_order_lines.snapshot.csv.

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import pandas as pd

LEGACY_COLUMNS = {
    "supplier_products": {"Tilroy_productId": "Remote_productId", "Tilroy_supplierId": "Remote_supplierId"},
    "buy_orders": {"Tilroy_supplierId": "Remote_supplierId"},
    "buy_order_lines": {"Tilroy_buyOrderId": "Remote_buyOrderId", "Tilroy_productId": "Remote_productId"},
}


def move(state, source, target):
    if source in state.columns:
        state[target] = state[target].combine_first(state[source]) if target in state.columns else state[source]
        state = state.drop(columns=[source])
    return state


def forward(stream, state):
    columns = LEGACY_COLUMNS[stream]
    if not set(columns) & set(state.columns):
        return None
    for legacy, current in columns.items():
        state = move(state, legacy, current)
    if "concat_attributes" in state.columns:
        state["Tilroy_concat_attributes"] = state["concat_attributes"]
        state["concat_attributes"] = state["concat_attributes"].where(state["concat_attributes"] == "ForcePATCH")
    else:
        state["concat_attributes"] = None
    return state


def reverse(stream, state):
    columns = LEGACY_COLUMNS[stream]
    if not set(columns.values()) & set(state.columns):
        return None
    for legacy, current in columns.items():
        state = move(state, current, legacy)
    if "Tilroy_concat_attributes" in state.columns:
        # The SDK clears this column on every row it writes, so where it is still set the row is unchanged.
        state["concat_attributes"] = state["Tilroy_concat_attributes"].combine_first(state["concat_attributes"])
        state = state.drop(columns=["Tilroy_concat_attributes"])
    elif "concat_attributes" in state.columns and stream != "supplier_products":
        # Orders and lines had no fingerprint before the SDK; the pre-SDK notebook reads the supplier products' one.
        state = state.drop(columns=["concat_attributes"])
    return state


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] != "--reverse"):
        sys.exit(__doc__)
    directory = Path(args[0])
    if not directory.is_dir():
        sys.exit(f"Not a directory: {directory}")
    convert = reverse if len(args) == 2 else forward
    for stream in LEGACY_COLUMNS:
        path = directory / f"{stream}.snapshot.csv"
        if not path.is_file():
            continue
        state = convert(stream, pd.read_csv(path, dtype=object))
        if state is not None:
            state.to_csv(path, index=False)
            print(f"{stream}: {len(state)} rows converted")
