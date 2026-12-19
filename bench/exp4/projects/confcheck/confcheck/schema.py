TYPES = {"string": str, "int": int}


def validate(doc, schema):
    """Return a list of error strings (empty = valid). schema: {"fields": {name: {"type": ..., "required": bool}}}."""
    errors = []
    for name, spec in schema["fields"].items():
        if name not in doc:
            if spec.get("required"):
                errors.append(f"{name}: required")
            continue
        if not isinstance(doc[name], TYPES[spec["type"]]) or isinstance(doc[name], bool):
            errors.append(f"{name}: expected {spec['type']}")
    return errors
