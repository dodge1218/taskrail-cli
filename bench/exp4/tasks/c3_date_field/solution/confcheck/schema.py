import datetime
import re

TYPES = {"string": str, "int": int}


def _is_date(v):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def validate(doc, schema):
    errors = []
    for name, spec in schema["fields"].items():
        if name not in doc:
            if spec.get("required"):
                errors.append(f"{name}: required")
            continue
        if spec["type"] == "date":
            if not _is_date(doc[name]):
                errors.append(f"{name}: expected date")
            continue
        if not isinstance(doc[name], TYPES[spec["type"]]) or isinstance(doc[name], bool):
            errors.append(f"{name}: expected {spec['type']}")
    return errors
