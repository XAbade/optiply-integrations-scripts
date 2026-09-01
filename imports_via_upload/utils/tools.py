import os
import importlib.util
import pandas as pd
import numpy as np

SNAPSHOT_CSV_SUFFIX = ".snapshot.csv"
SNAPSHOT_PARQUET_SUFFIX = ".snapshot.parquet"


def require_parquet_support():
    if importlib.util.find_spec("pyarrow") is None:
        raise ImportError(
            "pyarrow is required for parquet snapshot support. Install it in the ETL runtime before running this notebook."
        )

    return "pyarrow"


def _snapshot_path(stream, snapshot_dir, suffix):
    return os.path.join(snapshot_dir, f"{stream}{suffix}")


def _infer_default_snapshot_format(stream, snapshot_dir):
    if not os.path.isdir(snapshot_dir):
        return "csv"

    csv_count = 0
    parquet_count = 0
    stream_prefix = stream.rsplit("_", 1)[0] + "_"

    try:
        file_names = os.listdir(snapshot_dir)
    except OSError:
        return "csv"

    for file_name in file_names:
        if not file_name.startswith(stream_prefix):
            continue

        if file_name.endswith(SNAPSHOT_CSV_SUFFIX):
            csv_count += 1
        elif file_name.endswith(SNAPSHOT_PARQUET_SUFFIX):
            parquet_count += 1

    if parquet_count > 0 and importlib.util.find_spec("pyarrow") is not None:
        return "parquet"

    if csv_count > 0:
        return "csv"

    return "csv"


def _get_snapshot_storage(stream, snapshot_dir):
    csv_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_CSV_SUFFIX)
    parquet_path = _snapshot_path(stream, snapshot_dir, SNAPSHOT_PARQUET_SUFFIX)

    if os.path.isfile(csv_path):
        return "csv", csv_path

    if os.path.isfile(parquet_path):
        return "parquet", parquet_path

    default_format = _infer_default_snapshot_format(stream, snapshot_dir)
    if default_format == "parquet":
        return "parquet", parquet_path

    return "csv", csv_path


def _normalize_product_codes(snapshot):
    assert isinstance(snapshot, pd.DataFrame)
    for column in {"skuCode", "eanCode", "articleCode"}.intersection(snapshot.columns):
        values = snapshot[column]
        assert isinstance(values, pd.Series)
        snapshot[column] = values.astype("string").str.replace(r"^(\d+)\.0$", r"\1", regex=True)

    return snapshot


def _read_snapshot(snapshot_path, snapshot_format):
    if snapshot_format == "parquet":
        snapshot = pd.read_parquet(snapshot_path, engine=require_parquet_support())
    else:
        snapshot = pd.read_csv(snapshot_path, dtype="object")

    return _normalize_product_codes(snapshot)


def _write_snapshot(snapshot, snapshot_path, snapshot_format):
    snapshot = _normalize_product_codes(snapshot.copy())
    try:
        os.makedirs(os.path.dirname(snapshot_path), exist_ok=True)
    except OSError as exc:
        raise OSError(f"Could not create snapshot directory for {snapshot_path}") from exc
    if snapshot_format == "parquet":
        snapshot.to_parquet(snapshot_path, index=False, engine=require_parquet_support())
        return

    snapshot.to_csv(snapshot_path, index=False)


def get_snapshot(stream, snapshot_dir):
    snapshot_format, snapshot_path = _get_snapshot_storage(stream, snapshot_dir)

    if os.path.isfile(snapshot_path):
        return _read_snapshot(snapshot_path, snapshot_format)

    return None


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    snapshot_format, snapshot_path = _get_snapshot_storage(stream, snapshot_dir)
    snapshot = get_snapshot(stream, snapshot_dir)
    if snapshot is None:
        return None

    snapshot = snapshot.copy()
    delete_items = delete_items.copy()

    snapshot_pk = snapshot[pk]
    assert isinstance(snapshot_pk, pd.Series)
    snapshot[pk] = snapshot_pk.astype(str)
    delete_items[pk] = delete_items[pk].astype(str)
    updated_snapshot = pd.concat([snapshot, delete_items])
    updated_snapshot = updated_snapshot.drop_duplicates(pk, keep=False)
    _write_snapshot(updated_snapshot, snapshot_path, snapshot_format)

    return updated_snapshot


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None

    stream_data = stream_data.copy()
    return_data = None
    snapshot_format, snapshot_path = _get_snapshot_storage(stream, snapshot_dir)

    snapshot = get_snapshot(stream, snapshot_dir)
    if snapshot is not None:
        snapshot = snapshot.copy()
        snapshot_pk = snapshot[pk]
        assert isinstance(snapshot_pk, pd.Series)
        snapshot[pk] = snapshot_pk.astype(str)

    if snapshot is not None:
        # If snapshot is present, drop any duplicates from the return data
        stream_data[pk] = stream_data[pk].astype(str)
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        _write_snapshot(stream_data, snapshot_path, snapshot_format)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        _write_snapshot(stream_data, snapshot_path, snapshot_format)
        return_data = stream_data

    return return_data

def integer_converter(row):
    if row is None or row is pd.NA or (isinstance(row, float) and np.isnan(row)):
        return np.nan
    if isinstance(row, float):
        try:
            return str(int(row)).strip().zfill(13).replace("0" * 13, "")
        except (OverflowError, ValueError):
            return np.nan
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
