"""Projection and strict serialization for public half-hour busy calendars.

The public format intentionally contains only the window and merged,
half-hour-aligned busy cells.  This module is deliberately independent of
the normal, permissive iCalendar parser: public parsing works on ``bytes``
only and never reads files or populates the VTIMEZONE cache.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from icalendar.prop.dt import vDDDLists, vDDDTypes, vPeriod
from icalendar.tools import normalize_pytz

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = [
    "extract_public_busy",
    "parse_public_busy",
    "project_public_busy",
    "serialize_public_busy",
]

UTC = timezone.utc
HALF_HOUR = timedelta(minutes=30)
ONE_SECOND = timedelta(seconds=1)

PUBLIC_VERSION = "2.0"
PUBLIC_PRODID = "public-busy"

UID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")
_TIMESTAMP = r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z"
TIMESTAMP_RE = re.compile(rf"\A{_TIMESTAMP}\Z")
PERIOD_RE = re.compile(rf"\A{_TIMESTAMP}/{_TIMESTAMP}\Z")
NAME_RE = re.compile(r"\A[A-Za-z0-9-]+\Z")

_PUBLIC_CALENDAR_KEYS = {"VERSION", "PRODID"}
_PUBLIC_FREEBUSY_KEYS = {"UID", "DTSTAMP", "DTSTART", "DTEND", "FREEBUSY"}
_SINGLETONS = ("UID", "DTSTAMP", "DTSTART", "DTEND")
_BUSY_FBTYPES = {"BUSY", "BUSY-TENTATIVE", "BUSY-UNAVAILABLE"}
_ALL_FBTYPES = _BUSY_FBTYPES | {"FREE"}


def _invalid() -> ValueError:
    """Return a generic validation error.

    Error messages never include the supplied input, as required by the
    public calendar contract.
    """
    return ValueError("Invalid public busy calendar.")


def _utc_datetime(
    value: Any,
    *,
    half_hour_aligned: bool = False,
    require_utc_offset: bool = False,
) -> datetime:
    """Validate a datetime-like value and return its UTC representation."""
    if not isinstance(value, datetime) and hasattr(value, "dt"):
        value = value.dt

    if not isinstance(value, datetime):
        raise _invalid()
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise _invalid()
    if require_utc_offset and offset != timedelta(0):
        raise _invalid()
    if value.microsecond != 0:
        raise _invalid()

    result = value.astimezone(UTC)
    if half_hour_aligned and (result.second != 0 or result.minute % 30 != 0):
        raise _invalid()
    return result


def _validate_uid(uid: Any) -> str:
    if not isinstance(uid, str) or UID_RE.fullmatch(uid) is None:
        raise _invalid()
    return uid


def _validate_window(start: Any, end: Any) -> tuple[datetime, datetime]:
    window_start = _utc_datetime(start, half_hour_aligned=True, require_utc_offset=True)
    window_end = _utc_datetime(end, half_hour_aligned=True, require_utc_offset=True)
    if window_start >= window_end:
        raise _invalid()
    return window_start, window_end


def _validate_stamp(stamp: Any) -> datetime:
    return _utc_datetime(stamp, require_utc_offset=True)


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        value = value.astimezone(UTC)
    return value.strftime("%Y%m%dT%H%M%SZ")


def _entries(component: Any, name: str) -> list[Any]:
    try:
        value = component[name]
    except KeyError:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _assert_no_parameters(value: Any) -> None:
    parameters = getattr(value, "params", None)
    if parameters is not None and len(parameters) != 0:
        raise _invalid()


def _text_entry(entry: Any, expected: str | None = None) -> str:
    _assert_no_parameters(entry)
    if not isinstance(entry, str):
        raise _invalid()
    if expected is not None and entry != expected:
        raise _invalid()
    return entry


def _timestamp_from_groups(groups: tuple[str, ...]) -> datetime:
    try:
        return datetime(
            int(groups[0]),
            int(groups[1]),
            int(groups[2]),
            int(groups[3]),
            int(groups[4]),
            int(groups[5]),
            tzinfo=UTC,
        )
    except (ValueError, TypeError):
        raise _invalid() from None


def _parse_timestamp_text(text: str, *, half_hour_aligned: bool) -> datetime:
    match = TIMESTAMP_RE.fullmatch(text)
    if match is None:
        raise _invalid()
    result = _timestamp_from_groups(match.groups())
    if half_hour_aligned and (result.second != 0 or result.minute % 30 != 0):
        raise _invalid()
    return result


def _parse_period_text(
    text: str, *, half_hour_aligned: bool
) -> tuple[datetime, datetime]:
    match = PERIOD_RE.fullmatch(text)
    if match is None:
        raise _invalid()
    groups = match.groups()
    start = _timestamp_from_groups(groups[0:6])
    end = _timestamp_from_groups(groups[6:12])
    if start >= end:
        raise _invalid()
    if half_hour_aligned and (
        start.second != 0
        or start.minute % 30 != 0
        or end.second != 0
        or end.minute % 30 != 0
    ):
        raise _invalid()
    return start, end


def _period_from_value(
    value: Any, *, half_hour_aligned: bool, explicit_only: bool
) -> tuple[datetime, datetime]:
    """Extract a period from a library value or primitive."""
    if isinstance(value, vPeriod):
        if explicit_only and getattr(value, "by_duration", False):
            raise _invalid()
        start = value.start
        end = value.end
    elif isinstance(value, vDDDTypes):
        period = value.dt
        if not isinstance(period, tuple) or len(period) != 2:
            raise _invalid()
        start, end_or_duration = period
        if isinstance(end_or_duration, timedelta):
            if explicit_only:
                raise _invalid()
            end = normalize_pytz(start + end_or_duration)
        else:
            end = end_or_duration
    elif isinstance(value, tuple) and len(value) == 2:
        start, end_or_duration = value
        if isinstance(end_or_duration, timedelta):
            if explicit_only:
                raise _invalid()
            end = normalize_pytz(start + end_or_duration)
        else:
            end = end_or_duration
    elif isinstance(value, str):
        return _parse_period_text(value, half_hour_aligned=half_hour_aligned)
    else:
        raise _invalid()

    start_utc = _utc_datetime(start, half_hour_aligned=half_hour_aligned)
    end_utc = _utc_datetime(end, half_hour_aligned=half_hour_aligned)
    if start_utc >= end_utc:
        raise _invalid()
    return start_utc, end_utc


def _public_period_entries(freebusy_component: Any) -> Iterator[Any]:
    """Yield each FREEBUSY property value in stored occurrence order."""
    raw_values = _entries(freebusy_component, "FREEBUSY")
    for entry in raw_values:
        if isinstance(entry, vDDDLists):
            _assert_no_parameters(entry)
            yield from entry.dts
        elif isinstance(entry, list):
            yield from entry
        else:
            _assert_no_parameters(entry)
            yield entry


def extract_public_busy(
    calendar: Any,
) -> tuple[str, datetime, datetime, datetime, list[tuple[datetime, datetime]]]:
    """Validate a Calendar against the public format and return its data.

    The returned periods are normalized to UTC, aligned half-hour intervals
    in occurrence order with at least one empty half-hour cell between
    adjacent segments.
    """
    subcomponents = getattr(calendar, "subcomponents", None)
    if not isinstance(subcomponents, list) or len(subcomponents) != 1:
        raise _invalid()

    freebusy = subcomponents[0]
    if getattr(freebusy, "name", None) != "VFREEBUSY":
        raise _invalid()
    if getattr(freebusy, "subcomponents", []):
        raise _invalid()

    calendar_keys = {str(key).upper() for key in calendar}
    if calendar_keys != _PUBLIC_CALENDAR_KEYS:
        raise _invalid()

    version_entries = _entries(calendar, "VERSION")
    prodid_entries = _entries(calendar, "PRODID")
    if len(version_entries) != 1 or len(prodid_entries) != 1:
        raise _invalid()
    version = _text_entry(version_entries[0], PUBLIC_VERSION)
    prodid = _text_entry(prodid_entries[0], PUBLIC_PRODID)
    if version != PUBLIC_VERSION or prodid != PUBLIC_PRODID:
        raise _invalid()

    freebusy_keys = {str(key).upper() for key in freebusy}
    if not _PUBLIC_FREEBUSY_KEYS.issuperset(freebusy_keys):
        raise _invalid()
    for name in _SINGLETONS:
        if len(_entries(freebusy, name)) != 1:
            raise _invalid()

    uid_entry = _entries(freebusy, "UID")[0]
    stamp_entry = _entries(freebusy, "DTSTAMP")[0]
    start_entry = _entries(freebusy, "DTSTART")[0]
    end_entry = _entries(freebusy, "DTEND")[0]

    uid = _validate_uid(_text_entry(uid_entry))
    for datetime_entry in (stamp_entry, start_entry, end_entry):
        _assert_no_parameters(datetime_entry)
    stamp = _utc_datetime(stamp_entry)
    window_start = _utc_datetime(start_entry, half_hour_aligned=True)
    window_end = _utc_datetime(end_entry, half_hour_aligned=True)
    if window_start >= window_end:
        raise _invalid()

    segments: list[tuple[datetime, datetime]] = []
    previous_end: datetime | None = None
    for period_value in _public_period_entries(freebusy):
        segment_start, segment_end = _period_from_value(
            period_value,
            half_hour_aligned=True,
            explicit_only=True,
        )
        if segment_start < window_start or segment_end > window_end:
            raise _invalid()
        # Adjacent merged cells are represented as one segment.  Two
        # separate public segments therefore need at least one full
        # half-hour grid cell between them.
        if previous_end is not None and segment_start - previous_end < HALF_HOUR:
            raise _invalid()
        segments.append((segment_start, segment_end))
        previous_end = segment_end

    return uid, stamp, window_start, window_end, segments


def serialize_public_busy(calendar: Any) -> bytes:
    """Validate ``calendar`` and serialize it in the canonical public form."""
    uid, stamp, start, end, segments = extract_public_busy(calendar)
    lines = [
        "BEGIN:VCALENDAR",
        f"VERSION:{PUBLIC_VERSION}",
        f"PRODID:{PUBLIC_PRODID}",
        "BEGIN:VFREEBUSY",
        f"UID:{uid}",
        f"DTSTAMP:{_format_timestamp(stamp)}",
        f"DTSTART:{_format_timestamp(start)}",
        f"DTEND:{_format_timestamp(end)}",
    ]
    lines.extend(
        f"FREEBUSY:{_format_timestamp(segment_start)}/{_format_timestamp(segment_end)}"
        for segment_start, segment_end in segments
    )
    lines.extend(("END:VFREEBUSY", "END:VCALENDAR"))
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _build_public_calendar(
    uid: str,
    stamp: datetime,
    start: datetime,
    end: datetime,
    segments: list[tuple[datetime, datetime]],
) -> Any:
    # Imported lazily so importing this helper module never creates an
    # import cycle through Calendar.
    from icalendar.cal.calendar import Calendar
    from icalendar.cal.free_busy import FreeBusy
    from icalendar.prop.text import vText

    calendar = Calendar()
    calendar.add("VERSION", vText(PUBLIC_VERSION), encode=0)
    calendar.add("PRODID", vText(PUBLIC_PRODID), encode=0)

    freebusy = FreeBusy()
    freebusy.add("UID", vText(uid), encode=0)
    freebusy.add("DTSTAMP", vDDDTypes(stamp), encode=0)
    freebusy.add("DTSTART", vDDDTypes(start), encode=0)
    freebusy.add("DTEND", vDDDTypes(end), encode=0)

    for segment_start, segment_end in segments:
        period = vPeriod((segment_start, segment_end))
        # The public format forbids all property parameters, including the
        # library's default VALUE=PERIOD marker.
        period.params.clear()
        freebusy.add("FREEBUSY", period, encode=0)

    calendar.add_component(freebusy)
    return calendar


def _fbtype_from_parameters(parameters: Any) -> str:
    fbtype = None
    if parameters is not None:
        fbtype = parameters.get("FBTYPE")
    if isinstance(fbtype, list):
        raise _invalid()
    if fbtype is None:
        return "BUSY"
    if not isinstance(fbtype, str):
        fbtype = str(fbtype)
    normalized = fbtype.upper()
    if normalized not in _ALL_FBTYPES:
        raise _invalid()
    return normalized


def _source_periods(
    freebusy_component: Any,
) -> Iterator[tuple[datetime, datetime, str]]:
    raw_values = _entries(freebusy_component, "FREEBUSY")
    for entry in raw_values:
        if isinstance(entry, vDDDLists):
            parameters = getattr(entry, "params", None)
            for item in entry.dts:
                start, end = _period_from_value(
                    item,
                    half_hour_aligned=False,
                    explicit_only=False,
                )
                yield start, end, _fbtype_from_parameters(parameters)
            continue

        parameters = getattr(entry, "params", None)
        if isinstance(entry, list):
            for item in entry:
                start, end = _period_from_value(
                    item,
                    half_hour_aligned=False,
                    explicit_only=False,
                )
                item_parameters = getattr(item, "params", parameters)
                yield start, end, _fbtype_from_parameters(item_parameters)
        else:
            start, end = _period_from_value(
                entry,
                half_hour_aligned=False,
                explicit_only=False,
            )
            yield start, end, _fbtype_from_parameters(parameters)


def _mark_occupied_cells(
    cells: set[int],
    window_start: datetime,
    window_end: datetime,
    interval_start: datetime,
    interval_end: datetime,
) -> None:
    if interval_end <= window_start or interval_start >= window_end:
        return

    cell_count = (window_end - window_start) // HALF_HOUR
    first_cell = (interval_start - window_start) // HALF_HOUR
    last_cell = (interval_end - window_start - ONE_SECOND) // HALF_HOUR

    first_cell = max(0, first_cell)
    last_cell = min(cell_count - 1, last_cell)
    if first_cell <= last_cell:
        cells.update(range(first_cell, last_cell + 1))


def _merge_cells(
    window_start: datetime, cells: set[int]
) -> list[tuple[datetime, datetime]]:
    if not cells:
        return []

    runs: list[list[int]] = []
    for cell_index in sorted(cells):
        if runs and cell_index == runs[-1][1] + 1:
            runs[-1][1] = cell_index
        else:
            runs.append([cell_index, cell_index])

    segments: list[tuple[datetime, datetime]] = []
    for first, last in runs:
        segment_start = window_start + first * HALF_HOUR
        segment_end = window_start + (last + 1) * HALF_HOUR
        segments.append((segment_start, segment_end))
    return segments


def project_public_busy(
    source: Any,
    start: Any,
    end: Any,
    *,
    uid: Any,
    stamp: Any,
) -> Any:
    """Project direct ``VFREEBUSY/FREEBUSY`` data onto half-hour cells.

    The source calendar is only read.  The returned calendar is a fresh
    object and does not share mutable property or component state with it.
    """
    window_start, window_end = _validate_window(start, end)
    stamp_utc = _validate_stamp(stamp)
    uid_value = _validate_uid(uid)

    occupied_cells: set[int] = set()
    for component in getattr(source, "subcomponents", []):
        if getattr(component, "name", None) != "VFREEBUSY":
            continue
        for interval_start, interval_end, fbtype in _source_periods(component):
            if fbtype == "FREE":
                continue
            _mark_occupied_cells(
                occupied_cells,
                window_start,
                window_end,
                interval_start,
                interval_end,
            )

    segments = _merge_cells(window_start, occupied_cells)
    public_calendar = _build_public_calendar(
        uid_value, stamp_utc, window_start, window_end, segments
    )
    # The builder always creates the canonical structure; validating here
    # also keeps projection and serialization semantics identical.
    extract_public_busy(public_calendar)
    return public_calendar


def _unfold_lines(text: str) -> list[str]:
    unfolded = re.sub(r"(?:\r\n|\r|\n)[ \t]", "", text)
    return [line for line in re.split(r"\r\n|\r|\n", unfolded) if line]


def _split_content_line(line: str) -> tuple[str, str]:
    colon = line.find(":")
    if colon <= 0:
        raise _invalid()
    name = line[:colon]
    value = line[colon + 1 :]
    if ";" in name or NAME_RE.fullmatch(name) is None:
        raise _invalid()
    return name, value


def parse_public_busy(data: bytes) -> Any:
    """Parse the strict public-busy byte format into a ``Calendar``.

    Only ``bytes`` is accepted.  Folded content lines and comma-separated
    period lists are supported.  This parser has no file or timezone-cache
    side effects.
    """
    if not isinstance(data, bytes):
        raise _invalid()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _invalid() from None

    state = "initial"
    version: str | None = None
    prodid: str | None = None
    uid: str | None = None
    stamp: datetime | None = None
    start: datetime | None = None
    end: datetime | None = None
    segments: list[tuple[datetime, datetime]] = []
    saw_freebusy = False

    for line in _unfold_lines(text):
        name, value = _split_content_line(line)
        property_name = name.upper()

        if property_name == "BEGIN":
            component_name = value.upper()
            if state == "initial" and component_name == "VCALENDAR":
                state = "calendar"
            elif (
                state == "calendar"
                and component_name == "VFREEBUSY"
                and not saw_freebusy
            ):
                state = "freebusy"
                saw_freebusy = True
            else:
                raise _invalid()
            continue

        if property_name == "END":
            component_name = value.upper()
            if state == "freebusy" and component_name == "VFREEBUSY":
                state = "calendar"
            elif state == "calendar" and component_name == "VCALENDAR" and saw_freebusy:
                state = "done"
            else:
                raise _invalid()
            continue

        if state == "calendar":
            if property_name == "VERSION":
                if version is not None or value != PUBLIC_VERSION:
                    raise _invalid()
                version = value
            elif property_name == "PRODID":
                if prodid is not None or value != PUBLIC_PRODID:
                    raise _invalid()
                prodid = value
            else:
                raise _invalid()
            continue

        if state == "freebusy":
            if property_name == "UID":
                if uid is not None or UID_RE.fullmatch(value) is None:
                    raise _invalid()
                uid = value
            elif property_name == "DTSTAMP":
                if stamp is not None:
                    raise _invalid()
                stamp = _parse_timestamp_text(value, half_hour_aligned=False)
            elif property_name == "DTSTART":
                if start is not None:
                    raise _invalid()
                start = _parse_timestamp_text(value, half_hour_aligned=True)
            elif property_name == "DTEND":
                if end is not None:
                    raise _invalid()
                end = _parse_timestamp_text(value, half_hour_aligned=True)
            elif property_name == "FREEBUSY":
                for period_text in value.split(","):
                    if not period_text:
                        raise _invalid()
                    segments.append(
                        _parse_period_text(period_text, half_hour_aligned=True)
                    )
            else:
                raise _invalid()
            continue

        raise _invalid()

    if (
        state != "done"
        or version != PUBLIC_VERSION
        or prodid != PUBLIC_PRODID
        or uid is None
        or stamp is None
        or start is None
        or end is None
        or start >= end
    ):
        raise _invalid()

    calendar = _build_public_calendar(uid, stamp, start, end, segments)
    # Re-run the shared semantic validator so ordering, spacing, window and
    # parameter rules are enforced exactly as they are for output.
    extract_public_busy(calendar)
    return calendar
