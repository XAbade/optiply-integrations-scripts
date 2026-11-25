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

def normalize_enum_value(value):
    if not isinstance(value, str):
        return value
    return re.sub(r"\s+", "_", value.strip()).lower()


def normalize_enum_for_comparison(value):
    return re.sub(r"\s+", "_", str(value).strip()).upper()


def is_enum(value, meta):
    valid_options = meta.get("error", {}).get("format", []) or meta.get("validationFormat", {}).get("format", [])
    normalized_value = normalize_enum_for_comparison(value)
    normalized_options = [normalize_enum_for_comparison(option) for option in valid_options]
    if normalized_value not in normalized_options:
        return f"Value must be one of {valid_options}"
    return None

def _strptime_format(fmt):
    return fmt.replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d").replace("HH", "%H").replace("mm", "%M").replace("ss", "%S")

def _declared_formats(meta, default):
    # A mapping declares one format string or a list of accepted formats.
    formats = meta.get("error", {}).get("format", default)
    return [formats] if isinstance(formats, str) else list(formats)

def _format_error(kind, formats):
    if len(formats) == 1:
        return f"{kind} must be in format {_strptime_format(formats[0])}"
    return f"{kind} must be in one of the formats {formats}"

def is_date(value, meta):
    formats = _declared_formats(meta, "YYYY-MM-DD")
    for fmt in formats:
        try:
            datetime.strptime(value, _strptime_format(fmt))
            return None
        except Exception:
            pass
    return _format_error("Date", formats)

def parse_datetime(value, meta):
    """Return the naive datetime `value` denotes under the field's declared format(s), or None."""
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1]
    candidates = [value]
    # A bare YYYY-MM-DD also counts as midnight for datetime formats.
    if re.match(r'^\d{4}-\d{2}-\d{2}$', value):
        candidates.append(value + "T00:00:00")
    for fmt in _declared_formats(meta, "YYYY-MM-DDTHH:mm:ssZ"):
        for candidate in candidates:
            try:
                return datetime.strptime(candidate, _strptime_format(fmt).rstrip("Z"))
            except ValueError:
                pass
    return None

def is_datetime(value, meta):
    if parse_datetime(value, meta) is not None:
        return None
    return _format_error("Datetime", _declared_formats(meta, "YYYY-MM-DDTHH:mm:ssZ"))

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
            # Normalize enum values for validation: case-insensitive and spaces match underscores.
            normalized_value = normalize_enum_for_comparison(value)
            allowed_values = meta.get("error", {}).get("format", []) or meta.get("validationFormat", {}).get("format", [])
            normalized_allowed_values = [normalize_enum_for_comparison(option) for option in allowed_values]

            if normalized_value not in normalized_allowed_values:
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


def promotion_uplift_errors(row_dict, operation):
    # Optiply API (promotionProducts): unless the type is close_out, type and increase are both filled
    # or both empty (empty = no specific uplift), and a filled increase is not 0. A PATCH may send one
    # of the two when the other already exists in Optiply, which only the API can check.
    # Valid values are written back in the form the target sends (lowercase type, numeric increase).
    def is_blank(value):
        return value is None or (isinstance(value, str) and not value.strip()) or (not isinstance(value, str) and pd.isna(value))

    uplift_type = row_dict.get("specificUpliftType")
    increase = row_dict.get("specificUpliftIncrease")
    errors = {}
    if not is_blank(uplift_type):
        uplift_type = normalize_enum_value(str(uplift_type))
        if uplift_type in ("relative", "absolute", "close_out"):
            row_dict["specificUpliftType"] = uplift_type
        else:
            errors["specificUpliftType"] = "specificUpliftType must be relative, absolute, close_out or empty"
    if not is_blank(increase):
        try:
            increase = float(str(increase).replace(",", "."))
            row_dict["specificUpliftIncrease"] = increase
        except ValueError:
            errors["specificUpliftIncrease"] = "specificUpliftIncrease must be a number or empty"
    if errors or uplift_type == "close_out":
        return errors

    if not is_blank(increase) and increase == 0:
        errors["specificUpliftIncrease"] = (
            "specificUpliftIncrease must not be 0 unless specificUpliftType is close_out; leave both empty for no uplift"
        )
    elif is_blank(uplift_type) != is_blank(increase) and operation != "patch":
        errors["specificUpliftIncrease"] = (
            "specificUpliftType and specificUpliftIncrease must both be filled or both be empty"
        )
    return errors