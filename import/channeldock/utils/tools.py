import os
import pandas as pd
import json

def get_snapshot(stream, snapshot_dir, converters={}):
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"
    
    if os.path.isfile(parquet_path):
        snapshot = pd.read_parquet(parquet_path).astype("object", copy=False)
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
        snapshot = pd.read_parquet(parquet_path)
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
    "optiply_id", "productId", "orderId", "sellOrderId", "buyOrderId", "supplierId", "remoteId",
    "id", "composedProductId", "partProductId", "buyOrderLineId",
]


def _ensure_id_columns_str(df):
    """Convert known ID columns to string so parquet write never gets mixed int/str."""
    for col in _SNAPSHOT_ID_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype(str)
    return df


def snapshot_records(stream_data, stream, snapshot_dir, pk="id", return_full=False):
    if stream_data is None:
        return None

    return_data = None
    parquet_path = f"{snapshot_dir}/{stream}.snapshot.parquet"
    csv_path = f"{snapshot_dir}/{stream}.snapshot.csv"

    if os.path.isfile(parquet_path):
        snapshot = pd.read_parquet(parquet_path)
        snapshot[pk] = snapshot[pk].astype(str)
        snapshot = _ensure_id_columns_str(snapshot)
        file_format = "parquet"
    elif os.path.isfile(csv_path):
        snapshot = pd.read_csv(csv_path, dtype="object")
        snapshot[pk] = snapshot[pk].astype(str)
        file_format = "csv"
    else:
        snapshot = None
        file_format = "parquet"  # Default to parquet for new snapshots (backward compatibility)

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
        else:
            stream_data.to_csv(csv_path, index=False)
        if return_full:
            return stream_data
    else:
        # Otherwise, snapshot and use stream_data as the return
        if file_format == "parquet":
            stream_data.to_parquet(parquet_path, index=False)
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
def handle_invalid_dates(date_str, date_format='%Y-%m-%dT%H:%M:%S'):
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
        df.loc[:, column_name] = df[column_name].apply(lambda x: x.strftime('%Y-%m-%dT%H:%M:%S') + "Z" if pd.notna(x) else None)
    # If object/string, convert to datetime first then format
    elif df[column_name].dtype == 'object':
        # Convert to datetime with errors='coerce' to handle invalid dates
        datetime_series = pd.to_datetime(df[column_name], errors='coerce')
        # Use apply to handle NaT values safely
        df.loc[:, column_name] = datetime_series.apply(lambda x: x.strftime('%Y-%m-%dT%H:%M:%S') + "Z" if pd.notna(x) else None)
    else:
        df.loc[:, column_name] = None
    
    return df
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


###--------- CUSTOM MAPPINGS ---------###
'''
config.json example:
{
    "custom_mappings": {
        "products": {
            "ProductCode": "ProductCode"
        },
        "supplier_products/changed_item_suppliers_with_defaults": {
            "lotSize": "MinPurchaseQty"
        },
        "suppliers": {
            "SupplierCode": "SupplierCode"
        }
    }
}
'''
# Get custom mappings from config.json
def get_custom_mappings():
    CONFIG_PATH = "./config.json"
    if not os.path.exists(CONFIG_PATH):
        raise Exception("No 'config.json' provided.")

    # 1. Load the original data
    with open(CONFIG_PATH, "r") as f:
        config = json.load(f)

    # 2. Recursive function to physically delete keys with null values
    def scrub_none_values(obj):
        if isinstance(obj, dict):
            for key in list(obj.keys()):
                if obj[key] is None:
                    del obj[key]
                else:
                    scrub_none_values(obj[key])
        elif isinstance(obj, list):
            for item in obj:
                scrub_none_values(item)

    scrub_none_values(config)

    # 3. Overwrite config.json with the cleaned data
    with open(CONFIG_PATH, "w") as f:
        # indent=4 keeps the file human-readable
        json.dump(config, f, indent=4)

    # 4. Extract mappings for return
    custom_mapping_data = config.get("custom_mappings", {})
    
    prod_key = next((k for k in custom_mapping_data if k.startswith("products")), None)
    sup_key = next((k for k in custom_mapping_data if k.startswith("suppliers")), None)
    supp_key = next((k for k in custom_mapping_data if k.startswith("supplier_products")), None)

    # Assign mappings; return None if they are empty {}
    custom_product_mapping = custom_mapping_data.get(prod_key) if prod_key else None
    if not custom_product_mapping:
        custom_product_mapping = None

    custom_supplier_mapping = custom_mapping_data.get(sup_key) if sup_key else None
    if not custom_supplier_mapping:
        custom_supplier_mapping = None

    custom_supplier_product_mapping = custom_mapping_data.get(supp_key) if supp_key else None
    if not custom_supplier_product_mapping:
        custom_supplier_product_mapping = None

    return custom_product_mapping, custom_supplier_mapping, custom_supplier_product_mapping

# Apply custom mapping to input data
def apply_final_mapping(base_mapping, custom_mapping=None):
    """
    Merges mappings and transforms input data into a structured DataFrame.
    Returns None if no data is available or result is empty.
    """
    # 1. Merge standard and custom mappings
    # If custom_mapping exists, it overrides base_mapping keys
    if custom_mapping:
        final_mapping = {}
        for key, value in base_mapping.items():
            # If the key exists in custom_mapping, transform into {custom_value: base_value}
            if key in custom_mapping:
                custom_value = custom_mapping[key]
                final_mapping[custom_value] = value
            else:
                final_mapping[key] = value
    else:
        final_mapping = base_mapping

    return final_mapping
    