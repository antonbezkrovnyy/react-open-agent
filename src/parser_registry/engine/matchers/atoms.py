from functools import lru_cache

import regex


BUILTIN_PATTERNS = {}
PATTERN_REFERENCE = regex.compile(r"%\{([A-Za-z0-9_]+)(?::([A-Za-z_][A-Za-z0-9_]*))?\}")


def compile_pattern(pattern: str, patterns: dict[str, str]) -> regex.Pattern:
    definitions = {**BUILTIN_PATTERNS, **patterns}
    return _compile_pattern_cached(pattern, tuple(sorted(definitions.items())))


@lru_cache(maxsize=4096)
def _compile_pattern_cached(pattern: str, definition_items: tuple[tuple[str, str], ...]) -> regex.Pattern:
    definitions = dict(definition_items)
    expanded = pattern
    for _ in range(20):
        changed = False

        def replace(match: regex.Match) -> str:
            nonlocal changed
            name, capture = match.groups()
            if name not in definitions:
                raise ValueError(
                    f"unknown_pattern:{name}; добавьте его в patterns или используйте встроенное имя"
                )
            changed = True
            body = definitions[name]
            if body.startswith("^"):
                body = body[1:]
            if body.endswith("$") and not body.endswith(r"\$"):
                body = body[:-1]
            return f"(?<{capture}>{body})" if capture else f"(?:{body})"

        expanded = PATTERN_REFERENCE.sub(replace, expanded)
        if not changed:
            try:
                return regex.compile(expanded)
            except regex.error as error:
                raise ValueError(f"invalid_pattern_regex:{error}") from error
    raise ValueError("pattern_reference_depth_exceeded; проверьте циклические ссылки в patterns")


def run_pattern(pattern: str, value: str, patterns: dict[str, str]) -> dict:
    try:
        compiled = compile_pattern(pattern, patterns)
        match = compiled.fullmatch(value, timeout=1)
    except Exception as error:
        return {"ok": False, "captures": {}, "matched": "", "residual": value, "error": str(error)}
    if not match:
        return {
            "ok": False,
            "captures": {},
            "matched": "",
            "residual": value,
            "error": "no_match; pattern должен совпасть со всем входом слоя",
        }
    return {
        "ok": True,
        "captures": {key: item for key, item in match.groupdict().items() if item is not None},
        "matched": match.group(0),
        "residual": "",
        "error": None,
    }


def execute_pattern(pattern: str, input_value: str, patterns: dict[str, str]) -> dict:
    if pattern in BUILTIN_PATTERNS or pattern in patterns:
        pattern = f"%{{{pattern}}}"
    return run_pattern(pattern, input_value, patterns)


def diagnose_pattern(pattern: str, value: str, patterns: dict[str, str]) -> dict:
    try:
        compiled = compile_pattern(pattern, patterns)
        match = compiled.match(value, partial=True, timeout=1)
    except Exception as error:
        return {
            "ok": False,
            "captures": {},
            "matched": "",
            "residual": value,
            "partial": False,
            "span": None,
            "error": str(error),
        }
    if not match:
        return {
            "ok": False,
            "captures": {},
            "matched": "",
            "residual": value,
            "partial": False,
            "span": None,
            "error": "no_match",
        }
    return {
        "ok": True,
        "captures": {key: item for key, item in match.groupdict().items() if item is not None},
        "matched": match.group(0),
        "residual": value[match.end():],
        "partial": match.partial,
        "span": [match.start(), match.end()],
        "error": None,
    }


def probe_pattern(pattern: str, value: str, patterns: dict[str, str]) -> dict:
    try:
        compiled = compile_pattern(pattern, patterns)
        match = compiled.match(value, timeout=1)
    except Exception as error:
        return {"ok": False, "captures": {}, "matched": "", "residual": value, "error": str(error)}
    if not match:
        return {"ok": False, "captures": {}, "matched": "", "residual": value, "error": "no_match"}
    return {
        "ok": True,
        "captures": {key: item for key, item in match.groupdict().items() if item is not None},
        "matched": match.group(0),
        "residual": value[match.end():],
        "span": [match.start(), match.end()],
        "error": None,
    }


def search_pattern(pattern: str, value: str, patterns: dict[str, str], timeout_seconds: float = 1.0) -> dict:
    if pattern in BUILTIN_PATTERNS or pattern in patterns:
        pattern = f"%{{{pattern}}}"
    try:
        compiled = compile_pattern(pattern, patterns)
        match = compiled.search(value, timeout=timeout_seconds)
    except Exception as error:
        return {"ok": False, "captures": {}, "matched": "", "residual": value, "error": str(error)}
    if not match or match.start() == match.end():
        return {"ok": False, "captures": {}, "matched": "", "residual": value, "error": "no_match"}
    return {
        "ok": True,
        "captures": {key: item for key, item in match.groupdict().items() if item is not None},
        "matched": match.group(0),
        "residual": value[match.end():],
        "span": [match.start(), match.end()],
        "error": None,
    }


def diagnose_dependencies(pattern: str, value: str, patterns: dict[str, str]) -> dict:
    references = list(PATTERN_REFERENCE.finditer(pattern))
    for reference in references:
        result = diagnose_pattern(pattern[:reference.end()], value, patterns)
        if not result["ok"]:
            return {
                "ok": False,
                "name": reference.group(1),
                "capture": reference.group(2),
                "input": value,
                "matched": result["matched"],
                "residual": result["residual"],
                "partial": result["partial"],
                "span": result["span"],
                "captures": result["captures"],
                "error": result["error"],
            }
    if not references:
        result = diagnose_pattern(pattern, value, patterns)
        return {"ok": result["ok"], **result}
    result = diagnose_pattern(pattern, value, patterns)
    if result["residual"]:
        reference = references[-1]
        return {
            "ok": False,
            "name": reference.group(1),
            "capture": reference.group(2),
            "input": value,
            "matched": result["matched"],
            "residual": result["residual"],
            "partial": result["partial"],
            "span": result["span"],
            "captures": result["captures"],
            "error": "unmatched_suffix",
        }
    return {"ok": True, **result}

