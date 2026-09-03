import glob
import os
import pandas as pd
import pyarrow as pa

# Arrow's background thread pools have aborted the ETL container mid-run
# ("terminate called without an active exception" -> SIGABRT, exit -6).
# Snapshot files are small, so single-threaded parquet I/O costs nothing.
pa.set_cpu_count(1)
pa.set_io_thread_count(1)


def get_snapshot(stream, snapshot_dir, converters={}):
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"

    if os.path.isfile(parquet_path):
        snapshot = pd.read_parquet(parquet_path, use_threads=False).astype(
            "object", copy=False
        )
        # Pandas read_parquet does not support a `dtype` argument like read_csv.
        # To mimic `dtype="object"` (like CSV), forcibly convert all columns to object after reading.
        snapshot = snapshot.astype("object")
    elif os.path.isfile(csv_path):
        snapshot = pd.read_csv(csv_path, converters=converters, dtype="object")
    else:
        snapshot = None

    return snapshot


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"

    if os.path.isfile(parquet_path):
        snapshot = pd.read_parquet(parquet_path, use_threads=False)
        snapshot[pk] = snapshot[pk].astype(str)
        file_format = "parquet"
    elif os.path.isfile(csv_path):
        snapshot = pd.read_csv(csv_path, dtype="object")
        snapshot[pk] = snapshot[pk].astype(str)
        file_format = "csv"
    else:
        return None

    delete_items[pk] = delete_items[pk].astype(str)
    delete_items = pd.concat([snapshot, delete_items])
    delete_items = delete_items.drop_duplicates(pk, keep=False)

    # Save in the same format as the original file
    if file_format == "parquet":
        delete_items.to_parquet(parquet_path, index=False)
    else:
        delete_items.to_csv(csv_path, index=False)

    return delete_items


# ID columns that must be stored as string in snapshots (avoids PyArrow mixed-type errors)
_SNAPSHOT_ID_COLUMNS = [
    "optiply_id",
    "productId",
    "orderId",
    "sellOrderId",
    "buyOrderId",
    "supplierId",
    "remoteId",
    "id",
    "composedProductId",
    "partProductId",
    "buyOrderLineId",
]


def _ensure_id_columns_str(df):
    """Convert known ID columns to string so parquet write never gets mixed int/str."""
    for col in _SNAPSHOT_ID_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype(str)
    return df


def _infer_snapshot_format_from_input_dir(input_dir):
    """Infer snapshot format from INPUT_DIR when no snapshot exists yet.

    If the sync input is parquet-based, new snapshots should be parquet too.
    Otherwise we default to CSV for Hotglue/Singer compatibility.
    """
    if not input_dir or not os.path.isdir(input_dir):
        return "csv"

    parquet_files = glob.glob(
        os.path.join(input_dir, "**", "*.parquet"), recursive=True
    )
    if parquet_files:
        return "parquet"

    return "csv"


def _snapshot_file_format(stream, snapshot_dir, input_dir=None):
    """Return snapshot write format.

    Rules:
    1. If a snapshot already exists, preserve its current format.
    2. If no snapshot exists, infer the format from INPUT_DIR.
    3. If INPUT_DIR cannot be inspected, default to CSV.
    """
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"

    if os.path.isfile(parquet_path):
        return "parquet"
    if os.path.isfile(csv_path):
        return "csv"
    return _infer_snapshot_format_from_input_dir(input_dir)


def write_snapshot(snapshot_data, stream, snapshot_dir, input_dir=None):
    """Write a full snapshot using preserved/inferred snapshot format."""
    if snapshot_data is None:
        return None

    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"
    snapshot_data = _ensure_id_columns_str(snapshot_data.copy())
    file_format = _snapshot_file_format(stream, snapshot_dir, input_dir=input_dir)

    if file_format == "parquet":
        snapshot_data.to_parquet(parquet_path, index=False)
        if os.path.isfile(csv_path):
            os.remove(csv_path)
    else:
        snapshot_data.to_csv(csv_path, index=False)

    return snapshot_data


def snapshot_records(
    stream_data, stream, snapshot_dir, pk="id", return_full=False, input_dir=None
):
    if stream_data is None:
        return None

    return_data = None
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"

    file_format = _snapshot_file_format(stream, snapshot_dir, input_dir=input_dir)

    if os.path.isfile(parquet_path):
        snapshot = pd.read_parquet(parquet_path, use_threads=False)
        snapshot[pk] = snapshot[pk].astype(str)
        snapshot = _ensure_id_columns_str(snapshot)
    elif os.path.isfile(csv_path):
        snapshot = pd.read_csv(csv_path, dtype="object")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        snapshot = None

    stream_data = stream_data.copy()
    stream_data[pk] = stream_data[pk].astype(str)
    stream_data = _ensure_id_columns_str(stream_data)

    if snapshot is not None:
        # If snapshot is present, drop any duplicates from the return data
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        stream_data = _ensure_id_columns_str(stream_data)
        if file_format == "parquet":
            stream_data.to_parquet(parquet_path, index=False)
            if os.path.isfile(csv_path):
                os.remove(csv_path)
        else:
            stream_data.to_csv(csv_path, index=False)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        if file_format == "parquet":
            stream_data.to_parquet(parquet_path, index=False)
            if os.path.isfile(csv_path):
                os.remove(csv_path)
        else:
            stream_data.to_csv(csv_path, index=False)
        return_data = stream_data

    return return_data


# Extract remoteID from an Optiply API response
def extract_remoteId(obj):
    remoteId = obj.get("remoteIdMap")
    key = list(remoteId.keys())[0]
    remote_id = remoteId[key]
    return remote_id


# Handle invalid date formats or invalid dates out of range çike year 3000
def handle_invalid_dates(date_str, date_format="%Y-%m-%dT%H:%M:%S"):
    # Handle None, NaN, NaT upfront
    if date_str is None or pd.isna(date_str):
        return pd.NaT

    try:
        dt = pd.to_datetime(date_str, format=date_format)
        return dt
    except (ValueError, TypeError):
        return pd.NaT


# Format date column to ISO string with Z suffix (handles datetime, object, and None/NaN)
def format_date_column_to_iso(df, column_name):
    """
    Format a date column in a DataFrame to ISO format string with 'Z' suffix.
    Handles datetime64, object (string), None, NaN, and NaT.
    Sets column to None for invalid/missing dates, otherwise returns formatted string.

    Args:
        df: pandas DataFrame
        column_name: name of the column to format

    Returns:
        DataFrame with the column formatted (modifies in place)
    """
    if column_name not in df.columns:
        df.loc[:, column_name] = None
        return df

    # If already datetime64, format directly
    if pd.api.types.is_datetime64_any_dtype(df[column_name]):
        # Use apply to handle NaT values safely
        df.loc[:, column_name] = df[column_name].apply(
            lambda x: x.strftime("%Y-%m-%dT%H:%M:%S") + "Z" if pd.notna(x) else None
        )
    # If object/string, convert to datetime first then format
    elif df[column_name].dtype == "object":
        # Convert to datetime with errors='coerce' to handle invalid dates
        datetime_series = pd.to_datetime(df[column_name], errors="coerce", utc=True)
        # Use apply to handle NaT values safely
        df.loc[:, column_name] = datetime_series.apply(
            lambda x: x.strftime("%Y-%m-%dT%H:%M:%S") + "Z" if pd.notna(x) else None
        )
    else:
        df.loc[:, column_name] = None

    return df


# Concatenate columns - Used to compare record changes
_CONCAT_NUMERIC_COLUMNS = {
    "price",
    "stocklevel",
    "minimumstock",
    "minimumpurchasequantity",
    "purchaseinquantitiesof",
    "freestock",
    "deliverytime",
    "lotsize",
    "quantity",
    "subtotalvalue",
    "totalvalue",
    "partquantity",
}


def _normalize_concat_value(value, column_name):
    if pd.isna(value):
        return ""

    if str(column_name).lower() in _CONCAT_NUMERIC_COLUMNS:
        try:
            numeric_value = round(float(value), 10)
        except (TypeError, ValueError):
            return ""
        if numeric_value.is_integer():
            return str(int(numeric_value))
        return str(numeric_value).rstrip("0").rstrip(".")

    return str(value)


def concat_columns(df, columns, sep="|"):
    selected = df[columns].copy()
    for column in selected.columns:
        selected[column] = selected[column].apply(
            lambda value, col=column: _normalize_concat_value(value, col)
        )

    concatenated = selected.apply(lambda x: sep.join(x), axis=1)
    return concatenated


# check Price values - round to 2 decimal
def round_to_2(value):
    if (
        pd.isna(value)
        or not value
        or not str(value).replace(".", "").replace("-", "").isnumeric()
    ):
        return 0
    elif float(value) > 9999999.99:  # maximum our API accepts for a Price or Stock
        return 0
    else:
        return round(float(value), 2)


# check Stock values - round to integer
def round_to_0(value):
    if (
        pd.isna(value)
        or not value
        or not str(value).replace(".", "").replace("-", "").isnumeric()
    ):
        return 0
    elif float(value) > 9999999.99:  # maximum our API accepts for a Price or Stock
        return 0
    else:
        value = round(float(value), 2)
        return int(value)


# set NaN values to None on final payloads
def nan_to_none(value):
    return None if pd.isna(value) else value


# Function to validate EAN codes
def validate_attribute(value):
    if not pd.isna(value) and not pd.isnull(value) and len(str(value)) > 0:
        return str(value)
    else:
        return None


def convert_to_bool(val):
    if isinstance(val, bool):
        return val
    elif isinstance(val, str):
        if val.lower() == "true":
            return True
        elif val.lower() == "false":
            return False
    return val


# round numeric values to 0 decimal places except NaN, None, pd.NA
def round_numeric_to_0(value):
    if pd.isna(value):
        return value  # leave as is (NaN, None, pd.NA)
    if not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99:
        return 0
    else:
        value = round(float(value), 2)
        return int(value)


# round numeric values to 2 decimal places except NaN, None, pd.NA
def round_numeric_to_2(value):
    if pd.isna(value):
        return value  # leave as is (NaN, None, pd.NA)
    if not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99:
        return 0
    else:
        return round(float(value), 2)
