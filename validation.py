"""Lead validation and normalization."""
import re
import unicodedata

TEXT_LIMITS = {"name": 100, "product": 200, "comment": 1000}
MAX_QUANTITY = 1000

PHONE = re.compile(r"\+[1-9][0-9]{7,14}")
EMAIL = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]"
)
COUNTRY = re.compile(r"[A-Z]{2}")


def _has_bad_chars(text):
    """Control characters and lone surrogates."""
    return any(unicodedata.category(ch) in ("Cc", "Cs") and ch not in "\r\n\t" for ch in text)


def validate(data):
    """Return (lead, errors). The lead is usable only when errors is empty."""
    if not isinstance(data, dict):
        return {}, {"body": "must be a JSON object"}

    lead, errors = {}, {}
    for field in ("name", "phone", "email", "country", "product", "comment"):
        value = data.get(field)
        if value is None:
            value = ""
        if not isinstance(value, str):
            errors[field] = "must be a string"
            continue
        # Single-line fields are collapsed so they cannot fake extra message lines.
        value = value.strip() if field == "comment" else " ".join(value.split())
        if not value and field != "comment":
            errors[field] = "is required"
        elif _has_bad_chars(value):
            errors[field] = "contains invalid characters"
        elif len(value) > TEXT_LIMITS.get(field, 254):
            errors[field] = f"must be at most {TEXT_LIMITS.get(field, 254)} characters"
        else:
            lead[field] = value

    if "phone" in lead:
        lead["phone"] = re.sub(r"[ ().-]", "", lead["phone"])
        if not PHONE.fullmatch(lead["phone"]):
            errors["phone"] = "must be international, e.g. +351936218407"
    if "email" in lead and not EMAIL.fullmatch(lead["email"]):
        errors["email"] = "must be a valid address, e.g. name@example.com"
    if "country" in lead:
        lead["country"] = lead["country"].upper()
        if not COUNTRY.fullmatch(lead["country"]):
            errors["country"] = "must be a two-letter code, e.g. PT"

    quantity = data.get("quantity")
    if quantity is None:
        errors["quantity"] = "is required"
    elif type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        errors["quantity"] = f"must be an integer from 1 to {MAX_QUANTITY}"
    else:
        lead["quantity"] = quantity
    return lead, errors
