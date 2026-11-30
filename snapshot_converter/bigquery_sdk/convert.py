"""Convert a BigQuery tenant's checkpoints between the pre-SDK notebook and the SDK notebook.

Why it exists: three checkpoints differ between the two notebooks.
  pre-SDK (import/bigquery)            product_compositions keyed by `concat_ids` = `<remoteId>_<composed>_<part>`;
                                       buy_orders and buy_order_lines have no `concat_attributes`; source ids
                                       in `BQ_*` columns.
  SDK (import/bigquery-optiply-sdk)    product_compositions keyed by `concat_ids` = `<composed>_<part>`; every
                                       stream has `concat_attributes`; buy_order_lines carry `Remote_buyOrderId`.
A notebook that cannot find a known composition by its own key POSTs it again, and the SDK cannot remove the
lines of a deleted buy order without `Remote_buyOrderId`.
The SDK notebook runs the forward conversion itself at the start of every job (`bq_convert_legacy_checkpoints`,
Custom Helpers), before any ETL logic, so a cutover needs no manual step.

Forward (default): the same conversion as the notebook's, for running by hand on a snapshots directory.
  product_compositions  `concat_ids` of pre-SDK rows becomes `<composed>_<part>`.
  buy_orders            an empty `concat_attributes` is added (each known order is PATCHed once).
  buy_order_lines       `Remote_buyOrderId` is filled from `BQ_buyOrderId`; an empty `concat_attributes` is added.
  The `BQ_*` columns stay. The other checkpoints are shared as they are.

Reverse (`--reverse`, rollback): run before redeploying the pre-SDK notebook.
  product_compositions  `concat_ids` becomes `<remoteId>_<composed>_<part>` again, and `BQ_composedProductId` /
                        `BQ_partProductId` are filled on rows the SDK created, so a later forward run converts
                        them back.
  The columns the SDK added elsewhere stay; the pre-SDK notebook does not read them.

Both directions are idempotent (a second run writes nothing) and touch only product_compositions.snapshot.csv,
buy_orders.snapshot.csv and buy_order_lines.snapshot.csv.

Usage: python3 convert.py <snapshots-dir> [--reverse]
"""

import sys
from pathlib import Path

import pandas as pd


def forward(stream, state):
    if stream == "product_compositions":
        if "BQ_composedProductId" not in state.columns:
            return None
        pair = state["BQ_composedProductId"] + "_" + state["BQ_partProductId"]
        legacy = state["concat_ids"] == state["remoteId"] + "_" + pair
        state.loc[legacy, "concat_ids"] = pair
        return state if legacy.any() else None
    if stream == "buy_orders":
        if "concat_attributes" in state.columns:
            return None
        state["concat_attributes"] = None
        return state
    if "BQ_buyOrderId" not in state.columns:
        return None
    converted = state.reindex(columns=list(dict.fromkeys([*state.columns, "Remote_buyOrderId", "concat_attributes"])))
    converted["Remote_buyOrderId"] = converted["Remote_buyOrderId"].fillna(converted["BQ_buyOrderId"])
    return None if converted.equals(state) else converted


def reverse(stream, state):
    if stream != "product_compositions" or not {"Remote_composedProductId", "BQ_composedProductId"} & set(state.columns):
        return None
    converted = state.copy()
    for column in ("composedProductId", "partProductId"):
        legacy = converted.get(f"BQ_{column}", pd.Series(None, index=converted.index, dtype=object))
        converted[f"BQ_{column}"] = legacy.fillna(converted.get(f"Remote_{column}"))
    converted["concat_ids"] = (
        converted["remoteId"] + "_" + converted["BQ_composedProductId"] + "_" + converted["BQ_partProductId"]
    )
    return None if converted.equals(state) else converted


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] != "--reverse"):
        sys.exit(__doc__)
    directory = Path(args[0])
    if not directory.is_dir():
        sys.exit(f"Not a directory: {directory}")
    convert = reverse if len(args) == 2 else forward
    for stream in ("product_compositions", "buy_orders", "buy_order_lines"):
        path = directory / f"{stream}.snapshot.csv"
        if not path.is_file():
            continue
        state = convert(stream, pd.read_csv(path, dtype=object))
        if state is not None:
            state.to_csv(path, index=False)
            print(f"{stream}: {len(state)} rows converted")
