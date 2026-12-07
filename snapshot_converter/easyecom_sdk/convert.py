"""Convert EasyEcom checkpoints between the pre-SDK notebook (import/EasyEcom) and the SDK notebook
(import/EasyEcom-optiply-sdk).

    python3 convert.py <snapshots-dir>            # pre-SDK -> SDK (the SDK notebook also does this itself)
    python3 convert.py <snapshots-dir> --reverse  # SDK -> pre-SDK, for a rollback

Both directions are idempotent and keep every legacy column. Only three checkpoints differ:

- buy_orders: the SDK compares a fingerprint (`concat_attributes`); forward adds it empty, so an open order is
  PATCHed once when EasyEcom next sends it (the pre-SDK notebook PATCHed it on every run).
- buy_order_lines: the same, plus `Remote_buyOrderId` (the pre-SDK `BQ_buyOrderId`).
- product_compositions: the pre-SDK notebook kept one row per kit, keyed by the kit's cp_id; the SDK keeps one
  row per part, keyed `<kit cp_id>_<part cp_id>`. Reverse keeps one row per kit (the one the pre-SDK notebook
  wrote, else the oldest in Optiply); the other parts stay in Optiply but are no longer tracked by the pre-SDK
  notebook.
"""
import sys
from pathlib import Path

import pandas as pd


def _convert(directory, name, is_convertible, convert):
    path = directory / f"{name}.snapshot.csv"
    if not path.is_file() or not is_convertible(list(pd.read_csv(path, nrows=0).columns)):
        return
    frame = pd.read_csv(path, dtype=object)
    converted = convert(frame)
    if not converted.equals(frame):
        converted.to_csv(path, index=False)
        print(f"Converted {name} checkpoint: {len(converted)} rows")


def forward(directory):
    def buy_orders(frame):
        return frame.assign(concat_attributes=None)

    def buy_order_lines(frame):
        return frame.assign(Remote_buyOrderId=frame["BQ_buyOrderId"], concat_attributes=None)

    def product_compositions(frame):
        legacy = frame["remoteId"] == frame["BQ_composedProductId"]
        key = frame["BQ_composedProductId"] + "_" + frame["BQ_partProductId"]
        return frame.assign(remoteId=key.where(legacy, frame["remoteId"]), concat_ids=key.where(legacy, frame["concat_ids"]))

    _convert(directory, "buy_orders", lambda columns: "concat_attributes" not in columns, buy_orders)
    _convert(
        directory, "buy_order_lines",
        lambda columns: "BQ_buyOrderId" in columns and "Remote_buyOrderId" not in columns, buy_order_lines,
    )
    _convert(directory, "product_compositions", lambda columns: "BQ_composedProductId" in columns, product_compositions)


def reverse(directory):
    def buy_orders(frame):
        return frame.drop(columns=["concat_attributes"])

    def buy_order_lines(frame):
        # Lines the SDK created have no BQ_buyOrderId; a later forward run rebuilds Remote_buyOrderId from it.
        frame = frame.assign(BQ_buyOrderId=frame["BQ_buyOrderId"].fillna(frame["Remote_buyOrderId"]))
        return frame.drop(columns=["Remote_buyOrderId", "concat_attributes"], errors="ignore")

    def product_compositions(frame):
        # The row the pre-SDK notebook wrote still has its BQ_ columns; the SDK's own rows do not.
        order = pd.DataFrame({
            "sdk": frame["BQ_composedProductId"].isna(), "id": pd.to_numeric(frame["optiply_id"], errors="coerce"),
        }).sort_values(["sdk", "id"], kind="stable").index
        frame = frame.copy()
        for legacy, sdk in (("BQ_composedProductId", "Remote_composedProductId"), ("BQ_partProductId", "Remote_partProductId")):
            if sdk in frame.columns:
                frame[legacy] = frame[legacy].fillna(frame[sdk])
        frame = frame.loc[order].drop_duplicates("BQ_composedProductId").sort_index().reset_index(drop=True)
        kit = frame["BQ_composedProductId"]
        return frame.assign(remoteId=kit, concat_ids=kit + "_" + kit + "_" + frame["BQ_partProductId"])

    _convert(directory, "buy_orders", lambda columns: "concat_attributes" in columns, buy_orders)
    _convert(
        directory, "buy_order_lines",
        lambda columns: "BQ_buyOrderId" in columns and "Remote_buyOrderId" in columns, buy_order_lines,
    )
    _convert(directory, "product_compositions", lambda columns: "BQ_composedProductId" in columns, product_compositions)


def main():
    arguments = [argument for argument in sys.argv[1:] if argument != "--reverse"]
    if len(arguments) != 1 or not Path(arguments[0]).is_dir():
        sys.exit(__doc__)
    (reverse if "--reverse" in sys.argv[1:] else forward)(Path(arguments[0]))


if __name__ == "__main__":
    main()
