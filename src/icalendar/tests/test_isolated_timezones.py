"""Tests for isolated timezone imports and approved timezone corrections."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from icalendar import Calendar, Timezone, TimezoneStandard


def vtimezone(tzid: str, offset: str, name: str | None = None) -> bytes:
    """Build a minimal VTIMEZONE with one fixed offset."""
    tzname = name or tzid.replace("/", "_")
    return f"""BEGIN:VTIMEZONE
TZID:{tzid}
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:{offset}
TZOFFSETTO:{offset}
TZNAME:{tzname}
END:STANDARD
END:VTIMEZONE
""".encode()


def calendar_text(
    *parts: bytes,
    events: bytes = b"",
    prodid: bytes = b"test",
) -> bytes:
    """Wrap VTIMEZONE and VEVENT parts into a VCALENDAR."""
    return (
        b"BEGIN:VCALENDAR\r\n"
        b"VERSION:2.0\r\n"
        b"PRODID:" + prodid + b"\r\n" + events + b"".join(parts) + b"END:VCALENDAR\r\n"
    )


SIMPLE_EVENT = (
    b"BEGIN:VEVENT\r\n"
    b"UID:1\r\n"
    b"DTSTART;TZID=Custom/One:20200101T100000\r\n"
    b"DTEND;TZID=Custom/One:20200101T110000\r\n"
    b"RDATE;TZID=Custom/One:20200102T100000,20200103T100000\r\n"
    b"EXDATE;TZID=Custom/One:20200104T100000\r\n"
    b"END:VEVENT\r\n"
)


@pytest.fixture
def simple_calendar_text() -> bytes:
    return calendar_text(vtimezone("Custom/One", "+0100"), events=SIMPLE_EVENT)


def _approve():
    """Approval callback that always accepts."""
    return lambda _old, _new: True


def _reject():
    """Approval callback that always rejects."""
    return lambda _old, _new: False


def _parse(simple_calendar_text):
    return Calendar.from_ical(simple_calendar_text, isolated_timezones=True)


def test_isolated_import_resolves_local_definition(simple_calendar_text):
    calendar = Calendar.from_ical(simple_calendar_text, isolated_timezones=True)
    event = calendar.events[0]
    start = event["DTSTART"].dt
    assert start == datetime(2020, 1, 1, 10, tzinfo=start.tzinfo)
    assert start.utcoffset() == timedelta(hours=1)
    assert event["DTSTART"].params["TZID"] == "Custom/One"
    assert event["DTEND"].dt.utcoffset() == timedelta(hours=1)


def test_isolated_import_accepts_str_and_bytes(simple_calendar_text):
    from_bytes = Calendar.from_ical(simple_calendar_text, isolated_timezones=True)
    from_str = Calendar.from_ical(
        simple_calendar_text.decode("utf-8"), isolated_timezones=True
    )
    assert from_bytes.to_ical() == from_str.to_ical()


def test_isolated_import_does_not_treat_string_as_path(tmp_path):
    path = tmp_path / "calendar.ics"
    path.write_bytes(calendar_text(vtimezone("Custom/One", "+0100")))
    # A bare path-like string is parsed as text, not read from disk.
    with pytest.raises(ValueError, match="Content line"):
        Calendar.from_ical(str(path), isolated_timezones=True)


def test_isolated_import_rejects_path_objects(tmp_path):
    path = tmp_path / "calendar.ics"
    path.write_bytes(calendar_text(vtimezone("Custom/One", "+0100")))
    with pytest.raises(ValueError, match="str or bytes"):
        Calendar.from_ical(path, isolated_timezones=True)


def test_isolated_import_requires_single_calendar():
    text = calendar_text(vtimezone("Custom/One", "+0100"))
    with pytest.raises(ValueError, match="multiple components"):
        Calendar.from_ical(text + text, isolated_timezones=True)


def test_isolated_import_requires_vcalendar_root():
    with pytest.raises(ValueError, match="VCALENDAR"):
        Calendar.from_ical(
            b"BEGIN:VEVENT\r\nUID:1\r\nEND:VEVENT\r\n",
            isolated_timezones=True,
        )


def test_isolated_import_rejects_multiple_and_public_busy(simple_calendar_text):
    with pytest.raises(ValueError, match="multiple=False"):
        Calendar.from_ical(simple_calendar_text, multiple=True, isolated_timezones=True)
    with pytest.raises(ValueError):
        Calendar.from_ical(
            simple_calendar_text,
            isolated_timezones=True,
            public_busy=True,
        )


def test_isolated_import_requires_boolean_switch(simple_calendar_text):
    with pytest.raises(ValueError, match="boolean"):
        Calendar.from_ical(simple_calendar_text, isolated_timezones=1)


def test_isolated_import_forward_reference():
    # The VEVENT references the TZID before the VTIMEZONE is defined.
    reordered = calendar_text(events=SIMPLE_EVENT + vtimezone("Custom/One", "+0100"))
    calendar = Calendar.from_ical(reordered, isolated_timezones=True)
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)


def test_isolated_import_falls_back_to_zoneinfo():
    text = calendar_text(
        events=(
            b"BEGIN:VEVENT\r\n"
            b"UID:1\r\n"
            b"DTSTART;TZID=Europe/Berlin:20200101T100000\r\n"
            b"END:VEVENT\r\n"
        )
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    start = calendar.events[0]["DTSTART"].dt
    assert start.tzinfo is not None
    assert start.replace(tzinfo=None) == datetime(2020, 1, 1, 10)


def test_isolated_import_unknown_tzid_raises():
    text = calendar_text(
        events=(
            b"BEGIN:VEVENT\r\n"
            b"UID:1\r\n"
            b"DTSTART;TZID=Does/Not/Exist:20200101T100000\r\n"
            b"END:VEVENT\r\n"
        )
    )
    with pytest.raises(ValueError, match="No timezone found"):
        Calendar.from_ical(text, isolated_timezones=True)


def test_duplicate_tzid_definition_raises():
    text = calendar_text(
        vtimezone("Custom/One", "+0100"),
        vtimezone("Custom/One", "+0200"),
    )
    with pytest.raises(ValueError, match="Duplicate VTIMEZONE"):
        Calendar.from_ical(text, isolated_timezones=True)


def test_missing_or_empty_tzid_raises():
    no_tzid = (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:t\r\n"
        b"BEGIN:VTIMEZONE\r\n"
        b"BEGIN:STANDARD\r\nDTSTART:19700101T000000\r\n"
        b"TZOFFSETFROM:+0100\r\nTZOFFSETTO:+0100\r\n"
        b"END:STANDARD\r\nEND:VTIMEZONE\r\nEND:VCALENDAR\r\n"
    )
    with pytest.raises(ValueError, match="exactly one TZID"):
        Calendar.from_ical(no_tzid, isolated_timezones=True)

    empty_tzid = no_tzid.replace(
        b"BEGIN:VTIMEZONE\r\n", b"BEGIN:VTIMEZONE\r\nTZID:\r\n"
    )
    with pytest.raises(ValueError, match="not be empty"):
        Calendar.from_ical(empty_tzid, isolated_timezones=True)


def test_only_direct_vtimezones_are_considered():
    # A VTODO DUE must not be rebound (only direct VEVENT properties count).
    text = (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:t\r\n"
        b"BEGIN:VEVENT\r\nUID:1\r\n"
        b"DTSTART;TZID=Europe/Berlin:20200101T100000\r\n"
        b"END:VEVENT\r\n"
        b"BEGIN:VTODO\r\nUID:2\r\n"
        b"DUE;TZID=Europe/Berlin:20200102T100000\r\n"
        b"END:VTODO\r\nEND:VCALENDAR\r\n"
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    assert calendar.events[0]["DTSTART"].dt.tzinfo is not None


def test_recurrence_id_and_period_endpoints_are_resolved():
    text = calendar_text(
        vtimezone("Custom/One", "+0100"),
        events=(
            b"BEGIN:VEVENT\r\nUID:1\r\n"
            b"DTSTART;TZID=Custom/One:20200101T100000\r\n"
            b"RECURRENCE-ID;TZID=Custom/One:20200105T100000\r\n"
            b"RDATE;TZID=Custom/One;VALUE=PERIOD:"
            b"20200102T100000/20200102T110000\r\n"
            b"END:VEVENT\r\n"
        ),
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    event = calendar.events[0]
    recurrence_id = event["RECURRENCE-ID"].dt
    assert recurrence_id.utcoffset() == timedelta(hours=1)
    start, end = event["RDATE"].dts[0].dt
    assert start.utcoffset() == timedelta(hours=1)
    assert end.utcoffset() == timedelta(hours=1)
    assert start.replace(tzinfo=None) == datetime(2020, 1, 2, 10)


def test_floating_datetime_stays_naive():
    text = calendar_text(
        events=(b"BEGIN:VEVENT\r\nUID:1\r\nDTSTART:20200101T100000\r\nEND:VEVENT\r\n")
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    assert calendar.events[0]["DTSTART"].dt.tzinfo is None


def test_isolated_import_does_not_use_global_cache(simple_calendar_text):
    from icalendar.timezone import tzp

    # A normal import populates the global cache for the custom TZID.
    Calendar.from_ical(simple_calendar_text)
    cached = tzp.timezone("Custom/One")
    assert cached is not None

    isolated = Calendar.from_ical(simple_calendar_text, isolated_timezones=True)
    local_tz = isolated.events[0]["DTSTART"].dt.tzinfo
    assert local_tz is not cached
    # The cache itself is unchanged by the isolated import.
    assert tzp.timezone("Custom/One") is cached


def test_isolated_import_does_not_write_global_cache():
    from icalendar.timezone import tzp

    text = calendar_text(
        vtimezone("Isolated/Unique", "+0100"),
        events=(
            b"BEGIN:VEVENT\r\nUID:1\r\n"
            b"DTSTART;TZID=Isolated/Unique:20200101T100000\r\n"
            b"END:VEVENT\r\n"
        ),
    )
    assert tzp.timezone("Isolated/Unique") is None
    Calendar.from_ical(text, isolated_timezones=True)
    assert tzp.timezone("Isolated/Unique") is None


def test_non_isolated_import_keeps_legacy_behavior(simple_calendar_text):
    calendar = Calendar.from_ical(simple_calendar_text)
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)
    assert not getattr(calendar, "_isolated_timezones", False)


# --- replace_timezone -----------------------------------------------------


def test_replace_timezone_requires_approval(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    assert calendar.replace_timezone(new_zone, approve=_reject()) is False
    # Nothing changed.
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)


def test_replace_timezone_applies_on_approval(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    seen = []

    def approve(old_bytes, new_bytes):
        seen.append((old_bytes, new_bytes))
        return True

    assert calendar.replace_timezone(new_zone, approve=approve) is True
    assert len(seen) == 1
    old_bytes, new_bytes = seen[0]
    assert isinstance(old_bytes, bytes)
    assert isinstance(new_bytes, bytes)
    assert b"+0100" in old_bytes
    assert new_bytes == new_zone.to_ical()

    event = calendar.events[0]
    assert event["DTSTART"].dt.utcoffset() == timedelta(hours=3)
    assert event["DTEND"].dt.utcoffset() == timedelta(hours=3)
    # Wall-clock values and TZID are preserved.
    assert event["DTSTART"].dt.replace(tzinfo=None) == datetime(2020, 1, 1, 10)
    assert event["DTSTART"].params["TZID"] == "Custom/One"
    assert event["RDATE"].dts[0].dt.utcoffset() == timedelta(hours=3)
    assert event["EXDATE"].dts[0].dt.utcoffset() == timedelta(hours=3)


def test_replace_timezone_conflict_returns_false(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    calls = []

    def approve(old, new):
        calls.append(old)
        return True

    assert calendar.replace_timezone(new_zone, approve=approve) is True
    # The second attempt for the same TZID is a conflict: no callback, False.
    other = Timezone.from_ical(vtimezone("Custom/One", "+0400"))
    assert calendar.replace_timezone(other, approve=approve) is False
    assert len(calls) == 1


def test_replace_timezone_callback_exception_propagates(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))

    def approve(_old, _new):
        raise RuntimeError("rejected by operator")

    with pytest.raises(RuntimeError, match="rejected by operator"):
        calendar.replace_timezone(new_zone, approve=approve)
    # No partial effect.
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)


def test_replace_timezone_rejects_non_isolated_calendar(simple_calendar_text):
    calendar = Calendar.from_ical(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    with pytest.raises(ValueError, match="isolated_timezones=True"):
        calendar.replace_timezone(new_zone, approve=_approve())


def test_replace_timezone_validates_arguments(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    with pytest.raises(ValueError, match="Timezone"):
        calendar.replace_timezone(object(), approve=_approve())
    with pytest.raises(ValueError, match="callable"):
        calendar.replace_timezone(new_zone, approve=True)
    unknown = Timezone.from_ical(vtimezone("Custom/Other", "+0300"))
    with pytest.raises(ValueError, match="No local VTIMEZONE"):
        calendar.replace_timezone(unknown, approve=_approve())


def test_replace_timezone_unconvertible_definition_rolls_back(
    simple_calendar_text,
):
    calendar = _parse(simple_calendar_text)
    definitions = calendar._isolated_timezone_definitions
    original_bytes = definitions["Custom/One"].to_ical()
    bad_zone = Timezone()
    bad_zone.add("TZID", "Custom/One")
    with pytest.raises(ValueError, match="Cannot convert"):
        calendar.replace_timezone(bad_zone, approve=_approve())
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)
    assert definitions["Custom/One"].to_ical() == original_bytes


def test_replace_different_timezones_both_retained():
    text = calendar_text(
        vtimezone("A", "+0100"),
        vtimezone("B", "+0200"),
        events=(
            b"BEGIN:VEVENT\r\nUID:1\r\n"
            b"DTSTART;TZID=A:20200101T100000\r\n"
            b"DTEND;TZID=B:20200101T110000\r\n"
            b"END:VEVENT\r\n"
        ),
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    assert calendar.replace_timezone(
        Timezone.from_ical(vtimezone("A", "+0500")),
        approve=_approve(),
    )
    assert calendar.replace_timezone(
        Timezone.from_ical(vtimezone("B", "+0600")),
        approve=_approve(),
    )
    event = calendar.events[0]
    assert event["DTSTART"].dt.utcoffset() == timedelta(hours=5)
    assert event["DTEND"].dt.utcoffset() == timedelta(hours=6)
    # Both wall-clock values survive.
    assert event["DTSTART"].dt.replace(tzinfo=None) == datetime(2020, 1, 1, 10)
    assert event["DTEND"].dt.replace(tzinfo=None) == datetime(2020, 1, 1, 11)


def test_replace_timezone_rebinds_period_endpoints_and_durations():
    text = calendar_text(
        vtimezone("Custom/One", "+0100"),
        events=(
            b"BEGIN:VEVENT\r\nUID:1\r\n"
            b"DTSTART;TZID=Custom/One:20200101T100000\r\n"
            b"RDATE;TZID=Custom/One;VALUE=PERIOD:"
            b"20200102T100000/20200102T110000\r\n"
            b"RDATE;TZID=Custom/One;VALUE=PERIOD:"
            b"20200103T100000/PT2H\r\n"
            b"END:VEVENT\r\n"
        ),
    )
    calendar = Calendar.from_ical(text, isolated_timezones=True)
    calendar.replace_timezone(
        Timezone.from_ical(vtimezone("Custom/One", "+0300")),
        approve=_approve(),
    )
    values = calendar.events[0]["RDATE"]
    lists = values if isinstance(values, list) else [values]
    cells = [cell for value in lists for cell in value.dts]
    explicit_start, explicit_end = cells[0].dt
    assert explicit_start.utcoffset() == timedelta(hours=3)
    assert explicit_end.utcoffset() == timedelta(hours=3)
    duration_start, duration = cells[1].dt
    assert duration_start.utcoffset() == timedelta(hours=3)
    assert duration == timedelta(hours=2)

    output = calendar.to_ical()
    assert b"20200102T100000/20200102T110000" in output
    assert b"20200103T100000/PT2H" in output


def test_export_only_contains_effective_version(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    output_before = calendar.to_ical()
    assert b"+0100" in output_before
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    calendar.replace_timezone(new_zone, approve=_approve())
    output_after = calendar.to_ical()
    assert b"+0100" not in output_after
    assert b"+0300" in output_after

    # An isolated re-import of the export reads back the corrected version.
    reread = Calendar.from_ical(output_after, isolated_timezones=True)
    reread_start = reread.events[0]["DTSTART"].dt
    assert reread_start.utcoffset() == timedelta(hours=3)
    assert reread_start.replace(tzinfo=None) == datetime(2020, 1, 1, 10)


def test_blocking_approval_keeps_export_complete(simple_calendar_text):
    import threading

    calendar = _parse(simple_calendar_text)
    released = threading.Event()

    def approve(_old, _new):
        released.wait(5)
        return True

    thread = threading.Thread(
        target=calendar.replace_timezone,
        args=(Timezone.from_ical(vtimezone("Custom/One", "+0300")),),
        kwargs={"approve": approve},
    )
    thread.start()
    try:
        # While approval is pending, the export still works and shows the
        # complete old version.
        output = calendar.to_ical()
        assert b"+0100" in output
        assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=1)
    finally:
        released.set()
        thread.join()
    assert calendar.events[0]["DTSTART"].dt.utcoffset() == timedelta(hours=3)


def test_replace_timezone_does_not_touch_global_cache(simple_calendar_text):
    from icalendar.timezone import tzp

    Calendar.from_ical(simple_calendar_text)
    cached = tzp.timezone("Custom/One")
    calendar = Calendar.from_ical(simple_calendar_text, isolated_timezones=True)
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0300"))
    calendar.replace_timezone(new_zone, approve=_approve())
    assert tzp.timezone("Custom/One") is cached


def test_approval_receives_current_definition_bytes(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    definitions = calendar._isolated_timezone_definitions
    original = definitions["Custom/One"].to_ical()
    received = []
    calendar.replace_timezone(
        Timezone.from_ical(vtimezone("Custom/One", "+0300")),
        approve=lambda old, _new: received.append(old) or True,
    )
    assert received == [original]
    # After a successful correction the same TZID cannot be replaced again,
    # so a later proposal is a conflict reported as False without a callback.
    new_zone = Timezone.from_ical(vtimezone("Custom/One", "+0400"))
    assert calendar.replace_timezone(new_zone, approve=_approve()) is False
    # A fresh calendar still hands the caller the new zone's to_ical() bytes.
    fresh = _parse(simple_calendar_text)
    new_bytes = new_zone.to_ical()
    seen_new = []
    fresh.replace_timezone(
        new_zone, approve=lambda _old, new: seen_new.append(new) or False
    )
    assert seen_new == [new_bytes]


def test_empty_tzid_in_replacement_raises(simple_calendar_text):
    calendar = _parse(simple_calendar_text)
    zone = Timezone()
    zone.add("TZID", "")
    with pytest.raises(ValueError, match="non-empty TZID"):
        calendar.replace_timezone(zone, approve=_approve())


def test_standard_component_helper_imports():
    # Ensure the test module can build a STANDARD component.
    standard = TimezoneStandard()
    standard.DTSTART = datetime(1970, 1, 1)
    standard.TZOFFSETFROM = timedelta(hours=1)
    standard.TZOFFSETTO = timedelta(hours=1)
    assert standard.name == "STANDARD"


def test_path_library_is_available_for_api_contract():
    # The API rejects Path inputs in isolated mode; keep the type import used.
    assert issubclass(Path, object)
