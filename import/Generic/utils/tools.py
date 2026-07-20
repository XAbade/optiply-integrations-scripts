import os
import json
import pandas as pd


def _snapshot_paths(stream, snapshot_dir):
    return (
        f"{snapshot_dir}/{stream}.snapshot.parquet",
        f"{snapshot_dir}/{stream}.snapshot.csv",
    )


def _snapshot_format(stream, snapshot_dir):
    parquet_path, csv_path = _snapshot_paths(stream, snapshot_dir)
    if os.path.isfile(parquet_path):
        return "parquet"
    if os.path.isfile(csv_path):
        return "csv"
    return None


def _read_snapshot(path, file_format, converters=None):
    if file_format == "parquet":
        return pd.read_parquet(path).astype("object")
    return pd.read_csv(path, converters=converters or {}, dtype="object")


# ID columns that must be stored as string in snapshots (avoids mixed-type comparisons and parquet errors)
_SNAPSHOT_ID_COLUMNS = [
    "optiply_id", "productId", "orderId", "sellOrderId", "buyOrderId", "supplierId", "remoteId",
    "id", "composedProductId", "partProductId", "buyOrderLineId", "supplierProductId", "promotionId",
]


def _ensure_id_columns_str(df):
    df = df.copy()
    for col in _SNAPSHOT_ID_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(lambda x: str(x) if pd.notna(x) else x)
    return df


def _normalize_for_parquet(df):
    """Normalize mixed object columns before parquet write while preserving nulls."""
    out = _ensure_id_columns_str(df)
    for col in out.columns:
        if out[col].dtype == "object":
            types = {type(x) for x in out[col].dropna()}
            if len(types) > 1:
                out[col] = out[col].map(lambda x: str(x) if pd.notna(x) else pd.NA).astype("string")
    return out


def _write_snapshot(df, stream, snapshot_dir, file_format):
    parquet_path, csv_path = _snapshot_paths(stream, snapshot_dir)
    if file_format == "parquet":
        _normalize_for_parquet(df).to_parquet(parquet_path, index=False)
    else:
        df.to_csv(csv_path, index=False)


def write_snapshot(dataframe, stream, snapshot_dir, snapshot_format="csv"):
    """Fully replace/repair a snapshot; unlike snapshot_records, this does not merge rows."""
    if snapshot_format not in ("csv", "parquet"):
        raise ValueError("snapshot_format must be 'csv' or 'parquet'")

    file_format = _snapshot_format(stream, snapshot_dir) or snapshot_format
    snapshot_data = dataframe.copy()
    _write_snapshot(snapshot_data, stream, snapshot_dir, file_format)

    return snapshot_data.copy()


def get_snapshot(stream, snapshot_dir, converters=None):
    parquet_path, csv_path = _snapshot_paths(stream, snapshot_dir)
    if os.path.isfile(parquet_path):
        return _read_snapshot(parquet_path, "parquet", converters)
    if os.path.isfile(csv_path):
        return _read_snapshot(csv_path, "csv", converters)
    return None


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    file_format = _snapshot_format(stream, snapshot_dir)
    if file_format is None:
        return None

    parquet_path, csv_path = _snapshot_paths(stream, snapshot_dir)
    snapshot = _read_snapshot(parquet_path if file_format == "parquet" else csv_path, file_format)
    snapshot[pk] = snapshot[pk].astype(str)
    delete_items = delete_items.copy()
    delete_items[pk] = delete_items[pk].astype(str)
    delete_items = pd.concat([snapshot, delete_items])
    delete_items = delete_items.drop_duplicates(pk, keep=False)
    _write_snapshot(delete_items, stream, snapshot_dir, file_format)

    return delete_items


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False, snapshot_format="csv"):
    if stream_data is None:
        return None
    if snapshot_format not in ("csv", "parquet"):
        raise ValueError("snapshot_format must be 'csv' or 'parquet'")

    return_data = None
    file_format = _snapshot_format(stream, snapshot_dir) or snapshot_format
    parquet_path, csv_path = _snapshot_paths(stream, snapshot_dir)

    if os.path.isfile(parquet_path):
        snapshot = _read_snapshot(parquet_path, "parquet")
        snapshot[pk] = snapshot[pk].astype(str)
    elif os.path.isfile(csv_path):
        snapshot = _read_snapshot(csv_path, "csv")
        snapshot[pk] = snapshot[pk].astype(str)
    else:
        snapshot = None

    stream_data = stream_data.copy()
    stream_data[pk] = stream_data[pk].astype(str)

    if snapshot is not None:
        # If snapshot is present, drop any duplicates from the return data
        stream_data = pd.concat([snapshot, stream_data])
        return_data = stream_data.drop_duplicates(pk, keep=False)
        # Save the updated snapshot
        stream_data = stream_data.drop_duplicates(pk, keep="last")
        _write_snapshot(stream_data, stream, snapshot_dir, file_format)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        _write_snapshot(stream_data, stream, snapshot_dir, file_format)
        return_data = stream_data

    return return_data


# Extract remoteID from an Optiply API response
def extract_remoteId(obj):
    remoteId = obj.get("remoteIdMap")
    key = list(remoteId.keys())[0]
    remote_id = remoteId[key]
    return remote_id

# Handle invalid date formats or invalid dates out of range çike year 3000
def handle_invalid_dates(date_str, date_format='%Y-%m-%dT%H:%M:%S'):
    try:
        dt = pd.to_datetime(date_str, format=date_format)
        return dt
    except (ValueError, TypeError):
        return pd.NaT

# Concatenate columns - Used to compare product changes
def concat_columns(df, columns, sep='|'):
    # Select the specified columns and convert them to strings
    selected = df[columns].astype(str)

    # Concatenate the selected columns for each row
    concatenated = selected.apply(lambda x: sep.join(x), axis=1)
    return concatenated

# check Price values - round to 2 decimal
def round_to_2(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99: # maximum our API accepts for a Price or Stock
        return 0
    else:
        return round(float(value), 2)

# check Stock values - round to integer
def round_to_0(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99: # maximum our API accepts for a Price or Stock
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
        if val.lower() == 'true':
            return True
        elif val.lower() == 'false':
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


def get_custom_mappings(config_path="./config.json"):
    """Read custom product, supplier, and supplier-product mappings without modifying config.

    Returns (product_mapping, supplier_mapping, supplier_product_mapping). Empty/missing mappings
    are returned as None to match existing connector tuple behavior.
    """
    if not os.path.exists(config_path):
        raise Exception("No 'config.json' provided.")

    with open(config_path, "r") as f:
        config = json.load(f)

    def without_none_values(obj):
        if isinstance(obj, dict):
            return {
                key: without_none_values(value)
                for key, value in obj.items()
                if value is not None
            }
        if isinstance(obj, list):
            return [without_none_values(value) for value in obj if value is not None]
        return obj

    custom_mapping_data = without_none_values(config.get("custom_mappings", {}) or {})
    prod_key = next((k for k in custom_mapping_data if k.startswith("products")), None)
    sup_key = next((k for k in custom_mapping_data if k.startswith("suppliers")), None)
    supp_key = next((k for k in custom_mapping_data if k.startswith("supplier_products")), None)

    custom_product_mapping = custom_mapping_data.get(prod_key) if prod_key else None
    custom_supplier_mapping = custom_mapping_data.get(sup_key) if sup_key else None
    custom_supplier_product_mapping = custom_mapping_data.get(supp_key) if supp_key else None

    return (
        custom_product_mapping or None,
        custom_supplier_mapping or None,
        custom_supplier_product_mapping or None,
    )


def merge_mapping(base_mapping, custom_mapping=None):
    """Return a copy of base_mapping with custom values overriding matching base keys.

    This keeps the existing connector convention: custom mappings can replace source-column names
    for known target columns, but do not introduce ambiguous new target columns.
    """
    final_mapping = dict(base_mapping or {})
    if custom_mapping:
        for key in final_mapping:
            if key in custom_mapping:
                final_mapping[key] = custom_mapping[key]
    return final_mapping


def apply_mapping_to_dataframe(input_data, base_mapping, custom_mapping=None):
    """Apply an explicit target->source mapping to a DataFrame.

    Returns None for None/empty input or when no mapped columns are present. Custom mappings are
    merged with merge_mapping(base_mapping, custom_mapping).
    """
    if input_data is None or input_data.empty:
        return None

    final_mapping = merge_mapping(base_mapping, custom_mapping)
    result_df = pd.DataFrame()
    for final_col, source_col in final_mapping.items():
        if source_col in input_data.columns:
            result_df[final_col] = input_data[source_col]

    return result_df if not result_df.empty else None


def is_success_request(code):
    if pd.isna(code):
        return False
    try:
        code = int(code)
    except (TypeError, ValueError):
        return False
    return 200 <= code < 300


def successful_patch_records(records, response_col="response_code"):
    if records is None:
        return None
    if response_col not in records.columns:
        return records.iloc[0:0].copy()
    mask = records[response_col].apply(is_success_request).astype(bool)
    successful_records = records[mask].copy()
    return successful_records.drop(columns=[response_col])
