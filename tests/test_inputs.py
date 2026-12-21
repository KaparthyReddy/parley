from datetime import date, datetime, timedelta, timezone

import pytest

from parley.config import Settings
from parley.services import inputs
from parley.services.errors import ValidationError


def test_text_field_cleans_and_limits():
    assert inputs.text_field("  a   b  ", "Name", 10) == "a b"
    assert inputs.text_field("", "Name", 10, required=False) == ""
    with pytest.raises(ValidationError):
        inputs.text_field("   ", "Name", 10)
    with pytest.raises(ValidationError):
        inputs.text_field("x" * 11, "Name", 10)


def test_multiline_text_keeps_line_breaks():
    assert inputs.text_field("a  \r\nb\n\n", "Notes", 50, multiline=True) == "a\nb"


def test_int_field_rules():
    assert inputs.int_field("5", "N", 1, 10) == 5
    assert inputs.int_field("", "N", 1, 10, blank_ok=True) is None
    assert inputs.int_field("", "N", 1, 10, default=3) == 3
    assert inputs.int_field("0", "N", 0, 10, default=3) == 0
    for bad in ("", "abc", "2.5", "11", "-1"):
        with pytest.raises(ValidationError):
            inputs.int_field(bad, "N", 1, 10)


def test_float_field_rules():
    assert inputs.float_field("1.5", "W", 0.1, 10) == 1.5
    assert inputs.float_field("", "W", 0.1, 10, default=1.0) == 1.0
    for bad in ("x", "nan", "inf", "0", "11"):
        with pytest.raises(ValidationError):
            inputs.float_field(bad, "W", 0.1, 10)


def test_bool_field():
    assert inputs.bool_field("on") is True
    assert inputs.bool_field("TRUE") is True
    assert inputs.bool_field("") is False
    assert inputs.bool_field(None) is False


def test_date_field():
    assert inputs.date_field("2030-01-07", "D") == date(2030, 1, 7)
    assert inputs.date_field("", "D", blank_ok=True) is None
    for bad in ("", "07/01/2030", "2030-13-01"):
        with pytest.raises(ValidationError):
            inputs.date_field(bad, "D")


def test_local_datetime_converts_to_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    result = inputs.local_datetime("2030-01-07T09:00", "Start", ist)
    assert result.utcoffset() == timedelta(0)
    assert (result.hour, result.minute) == (3, 30)
    assert inputs.local_datetime("2030-01-07T09:00:30", "Start", ist) is not None
    with pytest.raises(ValidationError):
        inputs.local_datetime("tomorrow", "Start", ist)


def test_rubric_field():
    assert inputs.rubric_field(" a \r\n\r\nb\na\n") == ["a", "b"]
    with pytest.raises(ValidationError):
        inputs.rubric_field("\n".join(str(i) for i in range(11)))
    with pytest.raises(ValidationError):
        inputs.rubric_field("x" * 201)


def test_settings_timezone_falls_back_to_utc():
    assert Settings(timezone="Not/AZone").tz == timezone.utc
    kolkata = Settings(timezone="Asia/Kolkata").tz
    assert datetime(2030, 1, 7, 12, 0, tzinfo=kolkata).utcoffset() == timedelta(
        hours=5, minutes=30
    )
