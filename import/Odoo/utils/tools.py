import os
import pandas as pd
import numpy as np


def get_snapshot(stream, snapshot_dir):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        for column in snapshot.columns:
            if not column.lower().endswith("id"):
                continue
            values = snapshot[column]
            if pd.api.types.is_integer_dtype(values) or pd.api.types.is_float_dtype(values):
                if values.dropna().mod(1).eq(0).all():
                    # Object integers prevent left joins with missing IDs from adding .0 again.
                    snapshot[column] = values.astype("Int64").astype(object).where(values.notna(), np.nan)
            elif pd.api.types.is_object_dtype(values):
                snapshot[column] = values.replace(r"^(\d+)\.0+$", r"\1", regex=True)
    else:
        snapshot = None

    return snapshot


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        return None
    delete_items[pk] = delete_items[pk].astype(str)
    delete_items = pd.concat([snapshot, delete_items])
    delete_items = delete_items.drop_duplicates(pk, keep=False)
    delete_items.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)

    return delete_items


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None

    return_data = None

    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        snapshot = None

    if snapshot is not None:
        # If snapshot is present, drop any duplicats from the return data
        stream_data[pk] = stream_data[pk].astype(str)
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        stream_data.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
        return_data = stream_data

    return return_data

def integer_converter(row):
    if pd.isna(row):
        return np.nan
    if isinstance(row, float):
        return str(int(row)).strip().zfill(13).replace("0" * 13, "")
    if isinstance(row, int):
        return str(row).strip().zfill(13).replace("0" * 13, "")
    return (
        str(row).strip().zfill(13).replace("0" * 13, "")
    )  # For default, shopify's `variant.barcode` is 13 characters long