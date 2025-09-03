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
        # Accept values like "x,x" as floats by replacing comma with dot
        if isinstance(value, str):
            value = value.replace(",", ".")
        float_val = float(value)
        # Skip zero-value check for price fields
        
        
        # Check for 0.0 or 0.00 (or equivalent) for non-price fields
        rounded_val = round(float_val, 2)
        if rounded_val == 0.0:
            field_name = meta.get("name", "")
            if field_name == "price":
                return None
            return "Value cannot be 0.0 or 0.00"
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
    
    # If value looks like just a date (YYYY-MM-DD), append time components
    if isinstance(value, str) and re.match(r'^\d{4}-\d{2}-\d{2}$', value):
        value = value + "T00:00:00"
    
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

    # Build a quick-access dict for field config by name
    config_map = {f["name"]: f for f in field_configs}

    for field in field_configs:
        name = field["name"]
        meta = field
        if name not in row_dict:
            continue

        value = row_dict[name]

        # Consider value blank if None, NaN, or empty string
        is_blank = (
            value is None or
            (isinstance(value, float) and pd.isna(value)) or
            (isinstance(value, str) and value.strip() == "")
        )

        # Skip validation if value is blank and it's not required nor marked as cannot-be-blank
        if is_blank and not meta.get("required", False) and not meta.get("valueCannotBeBlank", False):
            continue

        # Skip type validation if value is blank (even if required)—leave required check to check_required_fields
        if is_blank:
            continue

        # Detect type validator
        type_key = meta.get("error", {}).get("type") or meta.get("validationFormat", {}).get("type")
        validator = TYPE_RULES.get(type_key)

        if type_key == "enum":
            # Normalize value and allowed enum values to uppercase
            normalized_value = str(value).upper()
            allowed_values = meta.get("error", {}).get("format", []) or meta.get("validationFormat", {}).get("format", [])
            allowed_values = [v.upper() for v in allowed_values]

            if normalized_value not in allowed_values:
                errors[name] = meta.get("customValidationErrorMessage", f"{name} must be one of {allowed_values}")
            continue

        if validator:
            error = validator(value, meta)
            if error:
                errors[name] = meta.get("customValidationErrorMessage", error)

    # 🔍 Add new cross-field rule: min < max check
    if "minimumStock" in row_dict and "maximumStock" in row_dict:
        min_val = row_dict["minimumStock"]
        max_val = row_dict["maximumStock"]

        try:
            # Only compare if both values are non-blank
            if (
                pd.notna(min_val) and str(min_val).strip() != "" and
                pd.notna(max_val) and str(max_val).strip() != ""
            ):
                min_val = float(min_val)
                max_val = float(max_val)
                if min_val >= max_val:
                    errors["minimumStock"] = "minimumStock must be smaller than maximumStock"
        except Exception:
            # Don't throw if casting fails; ignore and assume other validations caught it
            pass

    return errors