import pandas as pd
from datetime import datetime


def get_row_value(row, map, name):
    if map.get(name) is None:
        return None
    if map[name] not in row.index:
        return None
    value = row[map[name]]
    if pd.isnull(value):
        return None
    return value

def get_unlimited_stock(value):
    return not value

def get_status(isMakeItem, isPurchaseItem):
    if isMakeItem or isPurchaseItem:
        return "enabled"
    return "disabled"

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

def clean_nan(value):
    if pd.isna(value) or value == "nan":
        return "null"
    return value

# set NaN values to None on final payloads
def nan_to_none(value):
    return None if (pd.isna(value) or value == "nan") else value

### Optiply Functions ###
def handle_invalid_dates(date_str, date_format='%Y-%m-%dT%H:%M:%S'):
    try:
        dt = pd.to_datetime(date_str, format=date_format)
        return dt
    except ValueError:
        return pd.NaT

# Used to deal with eanCodes that sometimes came formated as 12345.0
def int_converter(value):
    try:
        return str(value.split(".")[0])
    except:
        return ""
    
# check Price and Stock values
def round_to_2(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99: # maximum our API accepts for a Price or Stock
        return 0
    else:
        return round(float(value), 2)
    
# Concatenate columns - Used to compare product changes
def concat_columns(df, columns, sep='|'):
    # Select the specified columns and convert them to strings
    selected = df[columns].astype(str)
    
    # Concatenate the selected columns for each row
    concatenated = selected.apply(lambda x: sep.join(x), axis=1)
    return concatenated

# check Stock values - round to integer
def round_to_0(value):
    if pd.isna(value) or not value or not str(value).replace(".", "").replace("-", "").isnumeric():
        return 0
    elif float(value) > 9999999.99: # maximum our API accepts for a Price or Stock
        return 0
    else:
        value = float(value)
        return round(value+0.01)