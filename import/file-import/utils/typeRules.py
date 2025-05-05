import pandas as pd
import re
from datetime import datetime

def is_string(value, meta):
    if not isinstance(value, str):
        return f"Expected string, got {type(value).__name__}"
    max_len = meta.get("warning", {}).get("max_length")
    if max_len and len(value) > int(max_len):
        return f"String exceeds max length of {max_len}"
    return None

def is_integer(value, meta):
    try:
        if isinstance(value, bool):  # prevent True/False from passing
            raise ValueError
        # allow numeric strings like "42", but reject non-numeric like "asdasd"
        int_val = int(value)
        return None
    except (ValueError, TypeError):
        return "Value must be an integer"

def is_float(value, meta):
    try:
        float(value)
        return None
    except (ValueError, TypeError):
        return "Value must be a float"

def is_boolean(value, meta):
    if isinstance(value, bool):
        return None
    if str(value).lower() in ["true", "false", "1", "0"]:
        return None
    return "Value must be a boolean (true/false)"

def is_email(value, meta):
    pattern = r"^[^@]+@[^@]+\.[^@]+$"
    if isinstance(value, str) and re.match(pattern, value):
        return None
    return "Value must be a valid email"

def is_enum(value, meta):
    valid_options = meta.get("error", {}).get("format", [])
    if str(value) not in valid_options:
        return f"Value must be one of {valid_options}"
    return None

def is_date(value, meta):
    fmt = meta.get("error", {}).get("format", "YYYY-MM-DD").replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d")
    try:
        datetime.strptime(value, fmt)
        return None
    except Exception:
        return f"Date must be in format {fmt}"

def is_datetime(value, meta):
    fmt = meta.get("error", {}).get("format", "YYYY-MM-DDTHH:mm:ssZ")
    fmt = fmt.replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d").replace("HH", "%H").replace("mm", "%M").replace("ss", "%S").replace("Z", "Z")
    try:
        # If Z is present, strip and check manually
        if value.endswith("Z"):
            value = value[:-1]
        datetime.strptime(value, fmt.rstrip("Z"))
        return None
    except Exception:
        return f"Datetime must be in format {fmt}"

def is_gln(value, meta):
    # GLN is a 13-digit numeric string
    if isinstance(value, str) and re.fullmatch(r"\d{13}", value):
        return None
    return "Value must be a 13-digit Global Location Number"

# Central dispatch
TYPE_RULES = {
    "string": is_string,
    "integer": is_integer,
    "float": is_float,
    "boolean": is_boolean,
    "email": is_email,
    "enum": is_enum,
    "date": is_date,
    "datetime": is_datetime,
    "gln": is_gln
}

def check_required_fields(row_dict, field_configs):
    errors = {}

    for field in field_configs:
        name = field["name"]
        is_required = field.get("required", False)
        cannot_be_blank = field.get("valueCannotBeBlank", False)

        if name not in row_dict:
            if is_required:
                errors[name] = "This field is required but missing"
            continue

        value = row_dict[name]

        if cannot_be_blank:
            if value is None or (isinstance(value, str) and value.strip() == "") or pd.isna(value):
                errors[name] = "This field cannot be blank"

    return errors

def validate_row(row_dict, field_configs):
    errors = {}

    for field in field_configs:
        name = field["name"]
        if name not in row_dict:
            continue

        value = row_dict[name]
        meta = field
        type_key = meta.get("error", {}).get("type") or meta.get("validationFormat", {}).get("type")

        if type_key:
            validator = TYPE_RULES.get(type_key)
            if validator:
                error = validator(value, meta)
                if error:
                    errors[name] = meta.get("customValidationErrorMessage", error)

    return errors