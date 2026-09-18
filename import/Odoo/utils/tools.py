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


def _snapshot_ids_as_strings(data):
    data = data.copy()
    for column in data.columns:
        if column.lower().endswith("id"):
            data[column] = data[column].map(
                lambda value: re.sub(r"^(\d+)\.0+$", r"\1", str(value)) if pd.notna(value) else value
            ).astype(object)
    return data


def get_snapshot(stream, snapshot_dir):
    path = f"{snapshot_dir}/{stream}.snapshot.csv"
    if not os.path.isfile(path):
        return None
    columns = pd.read_csv(path, nrows=0).columns
    id_types = {column: object for column in columns if column.lower().endswith("id")}
    snapshot = pd.read_csv(path, dtype=id_types)
    for column in id_types:
        values = snapshot[column].dropna()
        # Keep numeric joins compatible without float inference, precision loss or lost zeroes.
        if not values.empty and values.str.fullmatch(r"(?:0|[1-9]\d*)(?:\.0+)?").all():
            snapshot[column] = pd.Series(
                (int(value.split(".")[0]) if pd.notna(value) else value for value in snapshot[column]),
                index=snapshot.index, dtype=object,
            )
    return snapshot


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    if delete_items is None or delete_items.empty:
        return delete_items
    path = f"{snapshot_dir}/{stream}.snapshot.csv"
    if not os.path.isfile(path):
        return None
    snapshot = _snapshot_ids_as_strings(pd.read_csv(path, dtype=object))
    delete_items = _snapshot_ids_as_strings(delete_items)
    snapshot[pk] = snapshot[pk].astype(str)
    remaining = snapshot[~snapshot[pk].isin(delete_items[pk].astype(str))]
    remaining.to_csv(f"{snapshot_dir}/{stream}.snapshot.csv", index=False)
    return remaining


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None
    if stream_data.empty:
        return get_snapshot(stream, snapshot_dir) if return_full else stream_data

    return_data = None
    stream_data = _snapshot_ids_as_strings(stream_data)
    path = f"{snapshot_dir}/{stream}.snapshot.csv"
    # Keep stored IDs as text while combining schemas; numeric inference can add .0.
    snapshot = _snapshot_ids_as_strings(pd.read_csv(path, dtype=object)) if os.path.isfile(path) else None

    if snapshot is not None:
        snapshot[pk] = snapshot[pk].astype(str)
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