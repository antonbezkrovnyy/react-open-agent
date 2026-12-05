from datetime import datetime
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from normalization_schemas import NormalizationContext


class TransformError(ValueError):
    pass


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
    if context.reference_time is None:
        raise TransformError("missing_context:reference_time")
    if context.timezone is None:
        raise TransformError("missing_context:timezone")
    match = re.fullmatch(
        r"([A-Za-z]{3}) +([0-9]{1,2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})",
        value,
    )
    if match is None or match.group(1) not in MONTHS:
        raise TransformError("invalid_bsd_timestamp")
    try:
        zone = ZoneInfo(context.timezone)
    except ZoneInfoNotFoundError as error:
        raise TransformError("invalid_context:timezone") from error
    reference = context.reference_time.astimezone(zone)
    month, day, hour, minute, second = (
        MONTHS[match.group(1)],
        int(match.group(2)),
        int(match.group(3)),
        int(match.group(4)),
        int(match.group(5)),
    )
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
    if context.timezone is None:
        raise TransformError("missing_context:timezone")
    match = re.fullmatch(
        r"([A-Za-z]{3}) +([0-9]{1,2}) +([0-9]{4}) ([0-9]{2}):([0-9]{2}):([0-9]{2})",
        value,
    )
    if match is None or match.group(1) not in MONTHS:
        raise TransformError("invalid_bsd_timestamp")
    try:
        zone = ZoneInfo(context.timezone)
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


TRANSFORM_IMPLEMENTATIONS = {
    "to_integer_v1": to_integer_v1,
    "bsd_timestamp_no_year_v1": bsd_timestamp_no_year_v1,
    "bsd_timestamp_with_year_v1": bsd_timestamp_with_year_v1,
}
