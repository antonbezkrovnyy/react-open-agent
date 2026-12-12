from datetime import datetime
import ipaddress
import json
import re

from parser_agent.domain.models import FieldSpec


def missing_capture(captures: dict, name: str) -> bool:
    return name not in captures or captures[name] is None or captures[name] == ""

def conditions_match(captures: dict, conditions: dict[str, list[str]]) -> bool:
    return all(captures.get(field) in values for field, values in conditions.items())

def valid_timestamp(value) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    try:
        datetime.strptime(value, "%b %d %Y %H:%M:%S")
        return True
    except ValueError:
        pass
    try:
        datetime.strptime(f"2024 {value}", "%Y %b %d %H:%M:%S")
        return True
    except ValueError:
        pass
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False

def field_type_error(field: FieldSpec, value) -> str | None:
    valid = True
    if field.type == "string":
        valid = isinstance(value, str)
    elif field.type == "timestamp":
        valid = valid_timestamp(value)
    elif field.type == "integer":
        if isinstance(value, str):
            try:
                int(value)
                valid = True
            except ValueError:
                valid = False
        else:
            valid = not isinstance(value, bool) and isinstance(value, int)
    elif field.type == "ip":
        try:
            ipaddress.ip_address(value)
        except ValueError:
            valid = False
    elif field.type == "hex":
        valid = isinstance(value, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", value) is not None
    elif field.type == "boolean":
        valid = isinstance(value, bool) or (isinstance(value, str) and value in {"true", "false"})
    elif field.type == "json":
        if isinstance(value, (dict, list)):
            valid = True
        elif isinstance(value, str):
            try:
                json.loads(value)
                valid = True
            except ValueError:
                valid = False
        else:
            valid = False
    if not valid:
        return f"invalid_field_type:{field.name}:expected={field.type}"
    return None
