import json

from parser_registry.engine import pipeline


def try_parse(codec, raw, params):
    return pipeline.try_parse(codec, raw, params)


def json_resource_error(document):
    return pipeline.json_resource_error(document)


def probe_json(raw: str) -> dict:
    try:
        document, end = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError as error:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": f"invalid_json:{error}"}
    except RecursionError:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "resource_limit:json_recursion"}
    if not isinstance(document, dict):
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "json_object_expected"}
    resource_error = json_resource_error(document)
    if resource_error:
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": resource_error}
    if any(key.startswith("$") for key in document):
        return {"ok": False, "captures": {}, "matched": "", "residual": raw, "error": "reserved_field_collision"}
    matched = raw[:end]
    residual = raw[end:]
    return {
        "ok": True,
        "captures": document,
        "matched": matched,
        "residual": residual,
        "span": [0, end],
        "error": None,
        "fields": {
            **document,
            "$body": matched,
            "$remainder": residual,
            "$span": [0, end],
        },
    }
