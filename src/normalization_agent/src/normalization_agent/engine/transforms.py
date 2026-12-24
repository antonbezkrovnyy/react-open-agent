from datetime import datetime
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from normalization_agent.domain.models.registry import NormalizationContext


class TransformError(ValueError):
    pass


DEFAULT_TIMEZONE = "Europe/Moscow"


def to_integer_v1(value: object, context: NormalizationContext) -> int:
    if isinstance(value, bool):
        raise TransformError("invalid_integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value):
        return int(value)
    raise TransformError("invalid_integer")


MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}


def bsd_timestamp_no_year_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, str):
        raise TransformError("timestamp_requires_string")
    match = re.fullmatch(
        r"([A-Za-z]{3}) +([0-9]{1,2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})",
        value,
    )
    if match is None or match.group(1) not in MONTHS:
        raise TransformError("invalid_bsd_timestamp")
    try:
        zone = ZoneInfo(context.timezone or DEFAULT_TIMEZONE)
    except ZoneInfoNotFoundError as error:
        raise TransformError("invalid_context:timezone") from error
    month, day, hour, minute, second = (
        MONTHS[match.group(1)],
        int(match.group(2)),
        int(match.group(3)),
        int(match.group(4)),
        int(match.group(5)),
    )
    try:
        datetime(2000, month, day, hour, minute, second)
    except ValueError:
        raise TransformError("invalid_bsd_timestamp") from None
    if context.reference_time is None:
        raise TransformError("timestamp_requires_reference_time")
    reference = context.reference_time.astimezone(zone)
    candidates = []
    for year in (reference.year - 1, reference.year, reference.year + 1):
        try:
            candidates.append(datetime(year, month, day, hour, minute, second, tzinfo=zone))
        except ValueError:
            continue
    if not candidates:
        raise TransformError("invalid_bsd_timestamp")
    if context.timestamp_rollover == "past":
        eligible = [item for item in candidates if item <= reference]
        if not eligible:
            raise TransformError("timestamp_rollover_has_no_candidate")
        selected = max(eligible)
    elif context.timestamp_rollover == "future":
        eligible = [item for item in candidates if item >= reference]
        if not eligible:
            raise TransformError("timestamp_rollover_has_no_candidate")
        selected = min(eligible)
    else:
        selected = min(candidates, key=lambda item: (abs((item - reference).total_seconds()), item.isoformat()))
    return selected.isoformat()


def bsd_timestamp_with_year_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, str):
        raise TransformError("timestamp_requires_string")
    match = re.fullmatch(
        r"([A-Za-z]{3}) +([0-9]{1,2}) +([0-9]{4}) ([0-9]{2}):([0-9]{2}):([0-9]{2})",
        value,
    )
    if match is None or match.group(1) not in MONTHS:
        raise TransformError("invalid_bsd_timestamp")
    try:
        zone = ZoneInfo(context.timezone or DEFAULT_TIMEZONE)
    except ZoneInfoNotFoundError as error:
        raise TransformError("invalid_context:timezone") from error
    try:
        parsed = datetime(
            int(match.group(3)),
            MONTHS[match.group(1)],
            int(match.group(2)),
            int(match.group(4)),
            int(match.group(5)),
            int(match.group(6)),
            tzinfo=zone,
        )
    except ValueError as error:
        raise TransformError("invalid_bsd_timestamp") from error
    return parsed.isoformat()


def lowercase_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, str):
        raise TransformError("lowercase_requires_string")
    return value.lower()


def split_slash_first_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, str):
        raise TransformError("invalid_field_type:expected=string")
    return value.split("/", 1)[0]


def iso_datetime_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, str):
        raise TransformError("timestamp_requires_string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise TransformError("invalid_field_type:expected=timestamp") from error
    if parsed.utcoffset() is not None:
        return parsed.isoformat()
    if not context.timezone:
        raise TransformError("timestamp_requires_timezone")
    try:
        zone = ZoneInfo(context.timezone)
    except ZoneInfoNotFoundError as error:
        raise TransformError("invalid_context:timezone") from error
    return parsed.replace(tzinfo=zone).isoformat()


def timestamp_parts_v1(value: object, context: NormalizationContext) -> str:
    if not isinstance(value, dict):
        raise TransformError("timestamp_parts_require_object")
    try:
        month_value = value["month"]
        day = int(value["day"])
        time = value["time"]
    except (KeyError, TypeError, ValueError) as error:
        raise TransformError("invalid_timestamp_parts") from error
    if isinstance(month_value, str) and month_value in MONTHS:
        month = MONTHS[month_value]
    else:
        try:
            month = int(month_value)
        except (TypeError, ValueError) as error:
            raise TransformError("invalid_timestamp_parts") from error
    match = re.fullmatch(r"([0-9]{2}):([0-9]{2}):([0-9]{2})", time) if isinstance(time, str) else None
    if match is None:
        raise TransformError("invalid_timestamp_parts")
    year = value.get("year")
    if year in (None, ""):
        if not 1 <= month <= 12:
            raise TransformError("invalid_timestamp_parts")
        month_name = list(MONTHS)[month - 1]
        return bsd_timestamp_no_year_v1(f"{month_name} {day} {time}", context)
    try:
        zone = ZoneInfo(context.timezone or DEFAULT_TIMEZONE)
        parsed = datetime(
            int(year),
            month,
            day,
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            tzinfo=zone,
        )
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise TransformError("invalid_timestamp_parts") from error
    return parsed.isoformat()


TRANSFORM_IMPLEMENTATIONS = {
    "lowercase_v1": lowercase_v1,
    "to_integer_v1": to_integer_v1,
    "split_slash_first_v1": split_slash_first_v1,
    "iso_datetime_v1": iso_datetime_v1,
    "bsd_timestamp_no_year_v1": bsd_timestamp_no_year_v1,
    "bsd_timestamp_with_year_v1": bsd_timestamp_with_year_v1,
    "timestamp_parts_v1": timestamp_parts_v1,
}


TRANSFORM_METADATA = {
    "lowercase_v1": {
        "input_type": "string",
        "output_type": "string",
        "source_coverage": "full",
        "description": "Lowercase a single string value.",
        "positive_examples": [{"input": "Ab", "expected": "ab"}],
        "negative_examples": [{"input": 1, "error": "invalid_field_type:expected=string"}],
    },
    "to_integer_v1": {
        "input_type": "string",
        "output_type": "integer",
        "source_coverage": "full",
        "description": "Convert a decimal integer token captured as text into a real integer.",
        "positive_examples": [{"input": "22", "expected": 22}],
        "negative_examples": [{"input": "many", "error": "invalid_integer"}],
    },
    "split_slash_first_v1": {
        "input_type": "string",
        "output_type": "string",
        "source_coverage": "partial",
        "description": "Return only the first slash-delimited segment; preserve the complete source through a separate direct-capture rule.",
        "positive_examples": [{"input": "alpha/beta", "expected": "alpha"}],
        "negative_examples": [{"input": 17, "error": "invalid_field_type:expected=string"}],
    },
    "iso_datetime_v1": {
        "input_type": "string",
        "output_type": "timestamp",
        "source_coverage": "full",
        "description": (
            "Parse an ISO 8601 timestamp, preserving an explicit offset; "
            "naive input requires an explicit context timezone."
        ),
        "positive_examples": [{
            "input": "2026-12-18T12:34:56+03:00",
            "expected": "2026-12-18T12:34:56+03:00",
        }],
        "negative_examples": [{"input": "not-a-timestamp", "error": "invalid_field_type:expected=timestamp"}],
    },
    "bsd_timestamp_no_year_v1": {
        "input_type": "string",
        "output_type": "timestamp",
        "source_coverage": "full",
        "description": "Build ISO 8601 timestamp from one BSD timestamp string without year; missing year is inferred from context reference time.",
        "positive_examples": [{
            "input": "Oct 23 08:51:09",
            "expected": "2026-10-23T08:51:09+03:00",
            "context": {"reference_time": "2026-12-04T12:00:00+03:00", "timezone": "Europe/Moscow"},
        }],
        "negative_examples": [{"input": "Feb 30 08:51:09", "error": "invalid_bsd_timestamp"}],
    },
    "bsd_timestamp_with_year_v1": {
        "input_type": "string",
        "output_type": "timestamp",
        "source_coverage": "full",
        "description": "Build ISO 8601 timestamp from one BSD timestamp string that already carries an explicit year.",
        "positive_examples": [{
            "input": "Feb 12 2023 13:21:55",
            "expected": "2023-02-12T13:21:55+03:00",
        }],
        "negative_examples": [{"input": "Feb 30 2023 13:21:55", "error": "invalid_bsd_timestamp"}],
    },
    "timestamp_parts_v1": {
        "input_type": "json",
        "output_type": "timestamp",
        "source_coverage": "full",
        "description": "Build ISO 8601 timestamp from an object with logical names month, day, time and optional year. If year is absent, it is inferred from context reference time with timestamp_rollover.",
        "positive_examples": [{
            "input": {"month": "Dec", "day": 4, "time": "11:00:00", "year": 2026},
            "expected": "2026-12-04T11:00:00+03:00",
        }],
        "negative_examples": [{"input": {}, "error": "invalid_timestamp_parts"}],
    },
}
