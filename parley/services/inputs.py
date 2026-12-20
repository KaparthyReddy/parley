from __future__ import annotations

import math
from datetime import date, datetime, timezone, tzinfo

from .errors import ValidationError

TRUE_VALUES = frozenset({"on", "1", "true", "yes"})
DATETIME_FORMATS = ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M")


def text_field(
    value, label: str, max_len: int, *, required: bool = True, multiline: bool = False
) -> str:
    raw = value if isinstance(value, str) else ""
    if multiline:
        lines = [
            line.rstrip()
            for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ]
        cleaned = "\n".join(lines).strip()
    else:
        cleaned = " ".join(raw.split())
    if required and not cleaned:
        raise ValidationError(f"{label} is required.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{label} must be at most {max_len} characters.")
    return cleaned


def int_field(
    value,
    label: str,
    low: int,
    high: int,
    *,
    blank_ok: bool = False,
    default: int | None = None,
) -> int | None:
    text = value.strip() if isinstance(value, str) else value
    if text is None or text == "":
        if blank_ok:
            return None
        if default is not None:
            return default
        raise ValidationError(f"{label} is required.")
    try:
        number = int(text)
    except (TypeError, ValueError):
        raise ValidationError(f"{label} must be a whole number.") from None
    if number < low or number > high:
        raise ValidationError(f"{label} must be between {low} and {high}.")
    return number


def float_field(
    value, label: str, low: float, high: float, *, default: float | None = None
) -> float:
    text = value.strip() if isinstance(value, str) else value
    if text is None or text == "":
        if default is not None:
            return default
        raise ValidationError(f"{label} is required.")
    try:
        number = float(text)
    except (TypeError, ValueError):
        raise ValidationError(f"{label} must be a number.") from None
    if not math.isfinite(number) or number < low or number > high:
        raise ValidationError(f"{label} must be between {low:g} and {high:g}.")
    return number


def bool_field(value) -> bool:
    return isinstance(value, str) and value.strip().lower() in TRUE_VALUES


def date_field(value, label: str, *, blank_ok: bool = False) -> date | None:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        if blank_ok:
            return None
        raise ValidationError(f"{label} is required.")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"{label} must be a valid date.") from None


def local_datetime(value, label: str, tz: tzinfo) -> datetime:
    text = value.strip() if isinstance(value, str) else ""
    for pattern in DATETIME_FORMATS:
        try:
            naive = datetime.strptime(text, pattern)
        except ValueError:
            continue
        return naive.replace(tzinfo=tz).astimezone(timezone.utc)
    raise ValidationError(f"{label} must be a valid date and time.")


def rubric_field(value, label: str = "Rubric") -> list[str]:
    raw = value if isinstance(value, str) else ""
    items: list[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        item = " ".join(line.split())
        if item and item not in items:
            items.append(item)
    if len(items) > 10:
        raise ValidationError(f"{label} can have at most 10 points.")
    for item in items:
        if len(item) > 200:
            raise ValidationError(f"Each {label.lower()} point must be at most 200 characters.")
    return items
