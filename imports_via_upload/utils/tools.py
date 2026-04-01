import os
import pandas as pd
import numpy as np

SNAPSHOT_CSV_SUFFIX = ".snapshot.csv"
SNAPSHOT_PARQUET_SUFFIX = ".snapshot.parquet"


def require_parquet_support():
    try:
        import pyarrow  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "pyarrow is required for parquet snapshot support. Install it in the ETL runtime before running this notebook."
        ) from exc

    return "pyarrow"


def _snapshot_path(stream, snapshot_dir, suffix):
    return os.path.join(snapshot_dir, f"{stream}{suffix}")


def _read_snapshot(snapshot_path):
    if snapshot_path.endswith(".parquet"):
        return pd.read_parquet(snapshot_path, engine=require_parquet_support())

    return pd.read_csv(snapshot_path)


def _write_snapshot(snapshot, snapshot_path):
    os.makedirs(os.path.dirname(snapshot_path), exist_ok=True)
    snapshot.to_parquet(snapshot_path, index=False, engine=require_parquet_support())


def migrate_csv_snapshot_to_parquet(stream, snapshot_dir, overwrite=False):
    csv_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_CSV_SUFFIX)
    parquet_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX)

    if not os.path.isfile(csv_path):
        return None

    if os.path.isfile(parquet_path) and not overwrite:
        return parquet_path

    snapshot = pd.read_csv(csv_path)
    _write_snapshot(snapshot, parquet_path)

    return parquet_path


def migrate_csv_snapshots_to_parquet(snapshot_dir):
    if not os.path.isdir(snapshot_dir):
        return []

    migrated_streams = []

    for file_name in os.listdir(snapshot_dir):
        if not file_name.endswith(SNAPSHOT_CSV_SUFFIX):
            continue

        stream = file_name[: -len(SNAPSHOT_CSV_SUFFIX)]
        migrated_path = migrate_csv_snapshot_to_parquet(stream, snapshot_dir)
        if migrated_path is not None:
            migrated_streams.append(stream)

    return migrated_streams


def get_snapshot(stream, snapshot_dir):
    parquet_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX)
    csv_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_CSV_SUFFIX)

    if os.path.isfile(parquet_path):
        return _read_snapshot(parquet_path)

    if os.path.isfile(csv_path):
        migrated_path = migrate_csv_snapshot_to_parquet(stream, snapshot_dir)
        return _read_snapshot(migrated_path)

    return None


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    snapshot = get_snapshot(stream, snapshot_dir)
    if snapshot is None:
        return None

    snapshot = snapshot.copy()
    delete_items = delete_items.copy()

    snapshot[pk] = snapshot[pk].astype(str)
    delete_items[pk] = delete_items[pk].astype(str)
    updated_snapshot = pd.concat([snapshot, delete_items])
    updated_snapshot = updated_snapshot.drop_duplicates(pk, keep=False)
    _write_snapshot(updated_snapshot, _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX))

    return updated_snapshot


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None

    stream_data = stream_data.copy()
    return_data = None

    snapshot = get_snapshot(stream, snapshot_dir)
    if snapshot is not None:
        snapshot = snapshot.copy()
        snapshot[pk] = snapshot[pk].astype(str)

    if snapshot is not None:
        # If snapshot is present, drop any duplicates from the return data
        stream_data[pk] = stream_data[pk].astype(str)
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        _write_snapshot(stream_data, _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX))
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        _write_snapshot(stream_data, _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX))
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

def convert_to_bool(val):
    """Convert string boolean values to actual boolean values"""
    if isinstance(val, bool):
        return val
    elif isinstance(val, str):
        if val.lower() == 'true':
            return True
        elif val.lower() == 'false':
            return False
    return val
