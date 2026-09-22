import json
import os
import re
from contextlib import redirect_stdout
from decimal import Decimal, InvalidOperation
from typing import cast

import pandas as pd
import singer
from singer import Transformer


_PRODUCT_COLUMNS = {"skuCode": "product_sku", "eanCode": "product_ean"}
_REQUIRED_COLUMNS = ("order_id", "order_placed", "line_quantity")


def _is_blank(value):
    if value is None or value is pd.NA:
        return True
    if isinstance(value, str):
        return not value.strip()
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _text(value):
    return str(value).strip()


def _normalise_code(value):
    value = _text(value)
    return re.sub(r"^(\d+)\.0$", r"\1", value)


def _timestamp(value, field):
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if not isinstance(parsed, pd.Timestamp):
        raise ValueError(f"sellOrders field '{field}' contains an invalid datetime: {value!r}")
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value, field, default=None):
    if _is_blank(value):
        if default is not None:
            return Decimal(str(default))
        raise ValueError(f"sellOrders field '{field}' cannot be blank")
    try:
        number = Decimal(_text(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raise ValueError(f"sellOrders field '{field}' must be numeric: {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"sellOrders field '{field}' must be finite: {value!r}")
    return number


def build_sell_orders(order_lines, products_snapshot, product_entity_key) -> pd.DataFrame:
    """Return grouped SellOrders rows with flat target-compatible fields."""
    if product_entity_key not in _PRODUCT_COLUMNS:
        raise ValueError(
            "sellOrders product_entity_key must be exactly 'skuCode' or 'eanCode', "
            f"got {product_entity_key!r}"
        )

    required_columns = (*_REQUIRED_COLUMNS, _PRODUCT_COLUMNS[product_entity_key])
    missing_columns = [column for column in required_columns if column not in order_lines.columns]
    if missing_columns:
        raise ValueError(f"sellOrders input is missing required columns: {missing_columns}")

    rows = order_lines.copy()
    missing_values = {
        column: [str(index) for index, value in rows[column].items() if _is_blank(value)]
        for column in _REQUIRED_COLUMNS
    }
    missing_values = {column: indexes for column, indexes in missing_values.items() if indexes}
    if missing_values:
        raise ValueError(f"sellOrders required values are blank: {missing_values}")

    if products_snapshot is None or products_snapshot.empty:
        raise ValueError("sellOrders cannot resolve products: the fresh products snapshot is empty")
    required_product_columns = {"id", product_entity_key}
    missing_product_columns = sorted(required_product_columns.difference(products_snapshot.columns))
    if missing_product_columns:
        raise ValueError(
            "sellOrders cannot resolve products: products snapshot is missing "
            f"columns {missing_product_columns}"
        )

    products = products_snapshot[["id", product_entity_key]].copy()
    products["_match"] = products[product_entity_key].map(
        lambda value: "" if _is_blank(value) else _normalise_code(value)
    )
    products["_id"] = products["id"].map(lambda value: "" if _is_blank(value) else _normalise_code(value))
    products = products[(products["_match"] != "") & (products["_id"] != "")]
    ambiguous = products.groupby("_match")["_id"].nunique()
    ambiguous = ambiguous[ambiguous > 1]
    if not ambiguous.empty:
        raise ValueError(
            f"sellOrders product identifier '{product_entity_key}' is ambiguous: {ambiguous.index.tolist()}"
        )
    product_ids = products.drop_duplicates("_match").set_index("_match")["_id"].to_dict()

    identifier_column = _PRODUCT_COLUMNS[product_entity_key]
    rows["_match"] = rows[identifier_column].map(
        lambda value: "" if _is_blank(value) else _normalise_code(value)
    )
    rows["productId"] = rows["_match"].map(product_ids)
    rows = rows[rows["productId"].notna()].copy()
    if rows.empty:
        return pd.DataFrame(columns=["placed", "totalValue", "line_items"])

    rows["_quantity"] = rows["line_quantity"].map(lambda value: _number(value, "line_quantity"))
    rows["_subtotal"] = (
        rows["line_subtotalvalue"].map(
            lambda value: _number(value, "line_subtotalvalue", default=0)
        )
        if "line_subtotalvalue" in rows.columns
        else pd.Series(Decimal(0), index=rows.index)
    )

    # The target's established embedded-line model uses integer quantities.
    non_integer = rows["_quantity"].map(lambda value: value != value.to_integral_value())
    if non_integer.any():
        bad = rows.loc[non_integer, "line_quantity"].tolist()
        raise ValueError(f"sellOrders field 'line_quantity' must be an integer: {bad}")

    records = []
    for _, group in rows.groupby("order_id", sort=False):
        lines = []
        serialized_subtotals = []
        for _, row in group.iterrows():
            subtotal = row["_subtotal"].quantize(Decimal("0.01"))
            line = {
                "quantity": int(row["_quantity"]),
                "subtotalValue": float(subtotal),
                "productId": row["productId"],
            }
            serialized_subtotals.append(subtotal)
            if not _is_blank(row.get("line_placed")):
                line["placed"] = _timestamp(row["line_placed"], "line_placed")
            lines.append(line)

        record = {
            "placed": _timestamp(group.iloc[0]["order_placed"], "order_placed"),
            "totalValue": float(sum(serialized_subtotals, Decimal("0"))),
            "line_items": json.dumps(lines, separators=(",", ":")),
        }
        completed = next(
            (value for value in group.get("order_completed", pd.Series(dtype=object)) if not _is_blank(value)),
            None,
        )
        if completed is not None:
            record["completed"] = _timestamp(completed, "order_completed")
        records.append(record)

    output = pd.DataFrame(records)
    columns = ["placed", "totalValue", "line_items"]
    if "completed" in output.columns:
        columns.insert(2, "completed")
    return cast(pd.DataFrame, output[columns])


def _sell_order_schema(rows):
    properties = {
        "placed": {"type": ["string", "null"], "format": "date-time"},
        "totalValue": {"type": ["number", "null"]},
    }
    if "completed" in rows.columns and rows["completed"].notna().any():
        properties["completed"] = {"type": ["string", "null"], "format": "date-time"}
    properties["line_items"] = {"type": ["string", "null"]}
    return {"type": ["object", "null"], "properties": properties}


def write_sell_orders_singer(rows, output_dir, stream="SellOrders"):
    """Write flat SellOrders records while preserving omitted optional keys.

    The installed ``gluestick.to_singer`` cannot infer object/string columns
    because its string schema mapping is absent, so this is the compatibility
    path for the current ETL environment.
    """
    output = os.path.join(output_dir, "data.singer")
    mode = "a" if os.path.isfile(output) else "w"
    header = _sell_order_schema(rows)
    with open(output, mode) as handle, redirect_stdout(handle):
        singer.write_schema(stream, header, [])
        with Transformer() as transformer:
            for _, row in rows.iterrows():
                record = {key: value for key, value in row.items() if not _is_blank(value)}
                singer.write_record(stream, transformer.transform(record, header))
        singer.write_state({})
