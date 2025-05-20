import os
import pandas as pd
import gluestick as gs


def transform_products(products):
    # Remove duplicates
    # if products is not None:
    #     products = products.drop_duplicates("id", keep="first")

    # Renaming the columns
    products = products.rename(
        columns={
            "product_name": "name",
            "sku": "skuCode",
            "cost": "price",
            "inventory": "stockLevel",
            "active": "status",
            "cp_id": "remoteId",
            "product_id": "articleCode",
        }
    )

    # Adding 'unlimitedStock' column
    products["unlimitedStock"] = False

    #Implementing 'assembled' logic
    products["assembled"] = products["cp_sub_products_count"].astype(int) > 0

    # Dropping irrelevant columns
    # products = products.drop(columns=["virtual", "downloadable", "manage_stock","date_modified_gmt"])

    # Filling nan with 0
    # products["stockLevel"] = products["stockLevel"].astype("int64").fillna(0)
    # products["price"] = products["price"].astype("float").fillna(0.0)

    # Filling the rest with ''
    products = products.fillna("")
    products = products[
        [
            "remoteId",
            "name",
            "skuCode",
            "articleCode",
            "price",
            "unlimitedStock",
            "stockLevel",
            "status",
            "assembled",
            "created_at",
        ]
    ]

    return products

def transform_suppliers(suppliers):
    # Renaming the columns
    suppliers = suppliers.rename(
        columns={
            "vendor_name": "name",
            "vendor_c_id": "remoteId",
        }
    )
    suppliers = suppliers[
        [
            "name",
            "remoteId",
        ]
    ]
    return suppliers

def transform_sell_orders(sell_orders):
    # Renaming the columns
    sell_orders = sell_orders.rename(
        columns={
            "total_amount": "totalValue",
            "order_date": "placed",
            "reference_code":"remoteId"
        }
    )
    sell_orders = sell_orders[
        [
            "remoteId",
            "totalValue",
            "placed",
        ]
    ]
    return sell_orders

def transform_sell_order_lines(sell_orders, products_snapshot):
    # filter out empty line_items
    if sell_orders is not None:
        order_lines = sell_orders[sell_orders["suborders"] != "[]"]
    else:
        order_lines = None
    if order_lines is not None and not order_lines.empty and products_snapshot is not None and not products_snapshot.empty:

        # Getting the order lines from orders
        order_lines = gs.explode_json_to_rows(
            order_lines[["order_id", "suborders"]],
            "suborders"
        )
        #return order_lines
        # Selecting relevant columns
        order_lines = order_lines[
                [
                    "order_id",
                    "suborders.suborder_id",    
                    "suborders.sku",
                    "suborders.item_quantity",
                    "suborders.selling_price",
                ]
            ]
        # rename column sku
        order_lines = order_lines.rename(columns={"suborders.sku": "skuCode"})

        # products_snapshot["skuCode"] = products_snapshot["skuCode"].astype(str)
        # order_lines["skuCode"] = order_lines["skuCode"].astype(str)

        # order_lines = order_lines.merge(
        #     products_snapshot[["skuCode", "optiply_id"]],
        #     how="inner",
        #     on="skuCode"
        # )

        # Renaming and arranging the columns
        order_lines = order_lines.rename(
            columns={
                "suborders.suborder_id":"remote_id",
                "order_id":"sellorderid",
                "suborders.selling_price": "subtotalValue",
                "suborders.item_quantity": "quantity",
            }
        )            
        order_lines = order_lines[
            [
                "remote_id",
                "sellorderid",
                "skuCode",
                "subtotalValue",
                "quantity",
            ]
        ]
    return order_lines

def transform_returns(returns):
    return returns
def get_snapshot(stream, snapshot_dir, converters={}):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", converters=converters, dtype="object")
    else:
        snapshot = None

    return snapshot


def delete_from_snapshot(delete_items, stream, snapshot_dir, pk="id"):
    if os.path.isfile(f"{snapshot_dir}/{stream}.snapshot.csv"):
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", dtype="object")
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
        snapshot = pd.read_csv(f"{snapshot_dir}/{stream}.snapshot.csv", dtype="object")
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
    except ValueError:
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

def round_to_2_none(value):
    if pd.isna(value) or not str(value).replace(".", "").replace("-", "").isnumeric():
        return None  # ✅ this avoids sending 0.0
    try:
        value = float(value)
        if value > 9999999.99:
            return None  # ✅ too large? skip
        return round(value, 2)
    except:
        return None

# check Stock values - round to integer
def round_to_0(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99: # maximum our API accepts for a Price or Stock
        return 0
    else:
        value = round(float(value), 2)
        return int(value)

def round_or_none(value):
    if pd.isna(value):
        return None
    try:
        val = float(value)
        if val > 9999999.99:  # API limit
            return None
        return int(round(val))
    except (ValueError, TypeError):
        return None
    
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

def safe_get_int(row, field):
    val = row.get(field, None)
    return None if pd.isna(val) else int(val)