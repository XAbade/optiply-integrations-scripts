import csv
import os
import re
import shutil
import tempfile
from pathlib import Path

import pandas as pd
import numpy as np


def clean_snapshot_ids(snapshot_dir):
    """Persist numeric ID suffix repairs without pandas coercing other CSV fields."""
    for path in sorted(Path(snapshot_dir).glob("*.snapshot.csv")):
        temporary = None
        changed = 0
        try:
            with path.open(newline="", encoding="utf-8") as source:
                reader = csv.reader(source, strict=True)
                header = next(reader, None)
                if header is None:
                    continue
                id_columns = [i for i, name in enumerate(header) if name.lower().endswith("id")]
                if not id_columns:
                    continue
                with tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8",
                                                 dir=path.parent, delete=False) as output:
                    temporary = Path(output.name)
                    writer = csv.writer(output)
                    writer.writerow(header)
                    for row in reader:
                        if row and len(row) != len(header):
                            raise ValueError(f"Malformed snapshot row in {path}: line {reader.line_num}")
                        if row:
                            for i in id_columns:
                                normalized = re.sub(r"^(\d+)\.0+$", r"\1", row[i])
                                changed += normalized != row[i]
                                row[i] = normalized
                        writer.writerow(row)
                    output.flush()
                    os.fsync(output.fileno())
            if changed:
                backup_dir = path.parent / "id-cleanup-backups"
                backup_dir.mkdir(exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=backup_dir, prefix=path.name + ".",
                                                 suffix=".bak", delete=False) as backup, path.open("rb") as original:
                    shutil.copyfileobj(original, backup)
                    backup.flush()
                    os.fsync(backup.fileno())
                shutil.copymode(path, temporary)
                os.replace(temporary, path)
                print(f"Cleaned {changed} ID values in {path.name}; backup: {backup.name}")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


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