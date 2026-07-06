import ast
import json
import re

import pandas as pd
from datetime import datetime


def get_row_value(row, name):
    if map.get(name) is None:
        return None
    if map[name] not in row.index:
        return None
    value = row[map[name]]
    if pd.isnull(value):
        return None
    return value

def clean_null(input):
    if isinstance(input, list):
        return [clean_null(i) for i in input]
    elif isinstance(input, dict):
        output = {}
        for k, v in input.items():
            if v is not None:
                output[k] = clean_null(v)
        return output
    return input

def clean_payload(item):
    item = clean_dict_items(item)
    output = {}
    for k, v in item.items():
        if isinstance(v, datetime):
            dt_str = v.strftime("%Y-%m-%dT%H:%M:%SZ")
            if len(dt_str) > 20:
                output[k] = f"{dt_str[:-2]}:{dt_str[-2:]}"
            else:
                output[k] = dt_str
        elif isinstance(v, dict):
            output[k] = clean_payload(v)
        else:
            output[k] = v
    return output

def clean_dict_items(dict, value=None):
    return {k: v for k, v in dict.items() if v is not None}

def get_row_value(row, map, name):
    if map.get(name) is None:
        return None
    if map[name] not in row.index:
        return None
    value = row[map[name]]
    if pd.isnull(value):
        return None
    return value

def str_to_datetime(str):
    new_date = datetime.strptime(str, '%Y-%m-%dT%H:%M:%S')
    return new_date


# -----------------------------------------------------------------------------
# Generic notebook bridge
# Used by etl.ipynb load cells so Vendit can resolve timestamped sync-output
# files while still following the Generic `check_sync_output(...)` pattern.
# -----------------------------------------------------------------------------
def check_sync_output(input_data, name):
    """
    Returns the first sheet name that starts with `name` (case-insensitive)
    from a hotglue sync-output Reader object.
    """
    names = ast.literal_eval(str(input_data))

    match = next(
        (k for k in names if k.lower().startswith(name.lower())),
        None
    )

    return match


def clean_underscore_columns(df):
    """
    Removes columns that start or end with an underscore.
    """
    return df.loc[:,
        ~df.columns.str.startswith('_') &
        ~df.columns.str.endswith('_')
    ]


# -----------------------------------------------------------------------------
# Products custom zone
# Used before Generic Products mapping to normalize Vendit product prices and
# combine stock_changes into Optiply stockLevel.
# -----------------------------------------------------------------------------
def extract_sales_price(sales_prices_obj):
    """
    Extracts the first valid salesPriceEx from a salesPrices structure.
    """
    if isinstance(sales_prices_obj, dict) and "items" in sales_prices_obj:
        for item in sales_prices_obj["items"]:
            if "salesPriceEx" in item:
                try:
                    return float(item["salesPriceEx"])
                except Exception:
                    continue
    return 0.0


def filter_warehouses(df, warehouse_ids):
    if warehouse_ids and str(warehouse_ids).strip():
        ids = [int(x) for x in warehouse_ids.split(',')]
        df = df.copy()
        df["warehouseId"] = pd.to_numeric(df["warehouseId"], errors="coerce")
        return df[df["warehouseId"].isin(ids)]
    return df


def sum_available_stock(df):
    df = df.drop_duplicates(subset=["productId", "warehouseId"], keep="last").copy()
    df["productId"] = df["productId"].astype(str)
    df["warehouseId"] = df["warehouseId"].astype(str)
    df["availableStock"] = pd.to_numeric(df["availableStock"], errors="coerce").fillna(0).astype(int)
    return df.groupby("productId", as_index=False)["availableStock"].sum()


def merge_stock_level(products, stock_sum):
    products = products.copy()
    products["remoteId"] = products["remoteId"].astype(str)
    merged = products.merge(stock_sum, left_on="remoteId", right_on="productId", how="left")
    merged["availableStock"] = merged["availableStock"].fillna(0).astype(int)
    merged = merged.rename(columns={"availableStock": "stockLevel"})
    return merged.drop(columns=["productId"], errors="ignore")


# -----------------------------------------------------------------------------
# Nested order detail parsing
# Used by SellOrderLines, BuyOrders, BuyOrderLines, and ReceiptLines custom
# zones. Vendit returns detail lines as dict/list/string variants per stream.
# -----------------------------------------------------------------------------
def parse_order_details(val):
    """Parse nested details JSON/dict/list into a list of line-item dicts."""
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        return val.get("items", [val])
    if isinstance(val, str):
        for parser in (json.loads, ast.literal_eval):
            try:
                parsed = parser(val)
                if isinstance(parsed, list):
                    return parsed
                if isinstance(parsed, dict):
                    return parsed.get("items", [parsed])
            except Exception:
                continue
    return []


def explode_order_details(df, details_col="details"):
    """Explode a details column and flatten nested dicts into columns."""
    if df is None or df.empty:
        return df
    df = df.copy()
    df[details_col] = df[details_col].apply(parse_order_details)
    df = df[df[details_col].apply(lambda x: bool(x) and x is not None)].reset_index(drop=True)
    if df.empty:
        return df
    df = df.explode(details_col).reset_index(drop=True)
    details_df = pd.json_normalize(df[details_col])
    return pd.concat([df.drop(columns=[details_col]).reset_index(drop=True), details_df.reset_index(drop=True)], axis=1)


# -----------------------------------------------------------------------------
# BuyOrders completion detection
# Used by the BuyOrders custom zone to set completed only after receipts cover
# every known line for an order.
# -----------------------------------------------------------------------------
def _valid_value(value):
    return value is not None and str(value) not in ["", "nan", "None", "NaT", "<NA>"]


def _to_number(value, default=0):
    value = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    return default if pd.isna(value) else value


def _row_get(row, names, default=None):
    for name in names:
        if name in row.index and _valid_value(row.get(name)):
            return row.get(name)
    return default


def _buy_order_line_id(order_num, product_id):
    return f"{order_num}_{product_id}" if _valid_value(order_num) and _valid_value(product_id) else None


def get_completed_at_by_order(new_deliveries_df, snapshot_dir, open_orders_df=None):
    """Return completed timestamp per order when received qty covers every known line."""
    from utils.tools import get_snapshot

    ordered_lines = {}

    def add_ordered_line(line_id, order_num, product_id, quantity, source_priority):
        if not _valid_value(line_id):
            line_id = _buy_order_line_id(order_num, product_id)
        if not _valid_value(order_num) and _valid_value(line_id) and "_" in str(line_id):
            order_num = str(line_id).rsplit("_", 1)[0]
        if not (_valid_value(line_id) and _valid_value(order_num)):
            return
        quantity = _to_number(quantity, default=None)
        if quantity is None or quantity <= 0:
            return
        line_id = str(line_id)
        existing = ordered_lines.get(line_id)
        if existing is None or source_priority > existing["source_priority"]:
            ordered_lines[line_id] = {"orderNum": str(order_num), "quantity": quantity, "source_priority": source_priority}
        elif source_priority == existing["source_priority"]:
            existing["quantity"] = max(existing["quantity"], quantity)

    bol_snap = get_snapshot("buy_order_lines", snapshot_dir)
    if bol_snap is not None and not bol_snap.empty:
        for _, row in bol_snap.iterrows():
            add_ordered_line(_row_get(row, ["remoteId", "remoteid"]), _row_get(row, ["Remote_buyOrderId", "remote_buyorderid"]), _row_get(row, ["Remote_productId", "remote_productid"]), _row_get(row, ["quantity"]), 0)
    del bol_snap

    if open_orders_df is not None and not open_orders_df.empty and "details" in open_orders_df.columns:
        current_open_lines = explode_order_details(open_orders_df, "details")
    else:
        current_open_lines = open_orders_df.copy() if open_orders_df is not None else None
    if current_open_lines is not None and not current_open_lines.empty:
        for _, row in current_open_lines.iterrows():
            order_num = _row_get(row, ["purchaseOrderNumber"])
            product_id = _row_get(row, ["productId"])
            add_ordered_line(_buy_order_line_id(order_num, product_id), order_num, product_id, _row_get(row, ["amount", "amountOrdered", "quantity"]), 2)

    if new_deliveries_df is not None and not new_deliveries_df.empty:
        for _, row in new_deliveries_df.iterrows():
            order_num = _row_get(row, ["purchaseOrderNumber"])
            product_id = _row_get(row, ["productId"])
            add_ordered_line(_buy_order_line_id(order_num, product_id), order_num, product_id, _row_get(row, ["amountOrdered", "amount", "quantity"]), 2)

    receipt_records = []

    def add_receipt(receipt_remote_id, line_id, quantity, occurred):
        if not _valid_value(line_id):
            return
        quantity = _to_number(quantity, default=0)
        if quantity <= 0:
            return
        line_id = str(line_id)
        order_num = line_id.rsplit("_", 1)[0] if "_" in line_id else None
        if not _valid_value(order_num):
            return
        receipt_records.append({
            "receiptRemoteId": str(receipt_remote_id) if _valid_value(receipt_remote_id) else f"fallback_{line_id}_{occurred}",
            "lineId": line_id,
            "orderNum": str(order_num),
            "quantity": quantity,
            "occurred": occurred,
        })

    receipt_snap = get_snapshot("receipt_lines", snapshot_dir)
    if receipt_snap is not None and not receipt_snap.empty:
        for _, row in receipt_snap.iterrows():
            add_receipt(_row_get(row, ["remoteId", "remoteid"]), _row_get(row, ["Remote_buyOrderLineId", "remote_buyorderlineid", "buyOrderLineRemoteId"]), _row_get(row, ["quantity"]), _row_get(row, ["occurred", "deliveryDatetime", "deliverydatetime"]))
    del receipt_snap

    if new_deliveries_df is not None and not new_deliveries_df.empty:
        for _, row in new_deliveries_df.iterrows():
            order_num = _row_get(row, ["purchaseOrderNumber"])
            product_id = _row_get(row, ["productId"])
            line_id = _buy_order_line_id(order_num, product_id)
            if not _valid_value(line_id):
                continue
            header_id = _row_get(row, ["productPurchaseHeaderId"])
            receipt_remote_id = f"{header_id}_{product_id}" if _valid_value(header_id) else None
            add_receipt(receipt_remote_id, line_id, _row_get(row, ["amountDelivered", "quantity"]), _row_get(row, ["deliveryDatetime", "deliverydatetime", "occurred"]))

    if not ordered_lines or not receipt_records:
        return {}

    receipts_df = pd.DataFrame(receipt_records).drop_duplicates(subset=["receiptRemoteId"], keep="last")
    receipts_df["quantity"] = pd.to_numeric(receipts_df["quantity"], errors="coerce").fillna(0)
    receipts_df["occurred"] = receipts_df["occurred"].apply(lambda x: pd.to_datetime(x, errors="coerce", utc=True))
    delivered_by_line = receipts_df.groupby("lineId")["quantity"].sum().to_dict()
    latest_delivery_by_order = receipts_df.groupby("orderNum")["occurred"].max().to_dict()

    completed_at_by_order = {}
    for order_num in sorted({line["orderNum"] for line in ordered_lines.values()}):
        lines_for_order = {line_id: line for line_id, line in ordered_lines.items() if line["orderNum"] == order_num}
        if all(delivered_by_line.get(line_id, 0) >= line["quantity"] for line_id, line in lines_for_order.items()):
            completed_at = latest_delivery_by_order.get(order_num)
            if pd.notna(completed_at):
                completed_at_by_order[order_num] = completed_at

    return completed_at_by_order


# -----------------------------------------------------------------------------
# BuyOrders export-link/date normalization
# Used by BuyOrders custom mapping before the Generic buy order chain compares
# snapshots and exported Optiply orders.
# -----------------------------------------------------------------------------
def format_datetime_value(value):
    """Return a timezone-normalized ISO string, or None for invalid/missing values."""
    if value is None or str(value) in ["", "nan", "None", "NaT", "<NA>"]:
        return None
    parsed = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(parsed):
        return None
    return parsed.strftime('%Y-%m-%dT%H:%M:%S')


def clean_export_link_id(series):
    """Normalize Vendit optiplyId values for snapshot comparisons."""
    cleaned = series.astype(str).str.strip().replace(["", "nan", "None", "NaN", "<NA>"], pd.NA)

    def extract_link_id(value):
        if pd.isna(value):
            return value
        value = str(value).strip()
        if "/" in value:
            numeric_tokens = re.findall(r"\d+", value)
            value = numeric_tokens[-1] if numeric_tokens else value
        if re.fullmatch(r"\d+\.0+", value):
            return value.split(".")[0]
        return value

    return cleaned.apply(extract_link_id)


def normalize_buy_orders_df(df):
    """Normalize buy_orders DataFrame columns for consistency."""
    if df is None or df.empty:
        return df
    df = df.copy()
    if "remote_id" in df.columns:
        df["remote_id"] = df["remote_id"].astype(str)
    if "totalvalue" in df.columns:
        df["totalvalue"] = pd.to_numeric(df["totalvalue"], errors="coerce").fillna(0)
    if "optiplyId" in df.columns:
        df["optiplyId"] = df["optiplyId"].astype(str).replace(["nan", "None", ""], None)
    for col in ["placed", "completed", "expecteddeliverydate", "expectedDeliveryDate"]:
        if col in df.columns:
            df[col] = df[col].apply(format_datetime_value)
    return df


def format_datetime_columns(df):
    """Convert datetime columns to ISO string format for API."""
    if df is None or df.empty:
        return df
    df = df.copy()
    for col in ["placed", "completed"]:
        if col in df.columns:
            df[col] = df[col].apply(format_datetime_value)
    return df