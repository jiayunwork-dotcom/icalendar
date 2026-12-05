"""Isolated timezone handling for calendars that carry their own VTIMEZONEs.

When a calendar is imported with ``isolated_timezones=True``, the TZID
references inside it are resolved exclusively against the VTIMEZONE
components of that calendar:

* only VTIMEZONE components that are *direct* subcomponents of the
  VCALENDAR are considered,
* TZIDs are matched verbatim,
* a definition may appear after the properties that reference it,
* a TZID without a local definition is looked up in :mod:`zoneinfo`
  as a fall back,
* the global custom timezone cache of
  :data:`icalendar.timezone.tzp` is neither read nor written.

The module also implements the approved replacement of a calendar's own
VTIMEZONE definition.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, cast

from icalendar.prop.dt.list import vDDDLists
from icalendar.prop.dt.types import vDDDTypes

if TYPE_CHECKING:
    from icalendar.cal.calendar import Calendar
    from icalendar.cal.component import Component
    from icalendar.cal.timezone import Timezone

#: Properties of a direct VEVENT that may carry local, TZID-bearing
#: DATE-TIME values.
LOCAL_DATETIME_PROPERTIES = (
    "DTSTART",
    "DTEND",
    "RECURRENCE-ID",
    "RDATE",
    "EXDATE",
)


def _get_tzid_properties(component: Component) -> list:
    """Return the TZID property values of a VTIMEZONE component."""
    if "TZID" not in component:
        return []
    value = component["TZID"]
    return value if isinstance(value, list) else [value]


def validate_timezone_definitions(calendar: Calendar) -> dict[str, Timezone]:
    """Validate and index the direct VTIMEZONE components.

    Each VTIMEZONE must contain exactly one non-empty ``TZID`` property and
    the same TZID must not be defined twice within the calendar.

    Returns:
        A mapping of the verbatim TZID text to its VTIMEZONE component.

    Raises:
        ValueError: If a definition is invalid or duplicated.
    """
    definitions: dict[str, Timezone] = {}
    for component in calendar.subcomponents:
        if component.name != "VTIMEZONE":
            continue
        tzid_properties = _get_tzid_properties(component)
        if len(tzid_properties) != 1:
            raise ValueError(
                "Each VTIMEZONE must have exactly one TZID property, "
                f"got {len(tzid_properties)}."
            )
        tzid = str(tzid_properties[0])
        if not tzid:
            raise ValueError("The TZID of a VTIMEZONE must not be empty.")
        if tzid in definitions:
            raise ValueError(f"Duplicate VTIMEZONE definition for TZID {tzid!r}.")
        definitions[tzid] = cast("Timezone", component)
    return definitions


def _localize(wall_time: datetime, tzinfo) -> datetime:
    """Attach ``tzinfo`` to a naive wall-clock datetime."""
    if hasattr(tzinfo, "localize"):  # pytz compatibility
        return tzinfo.localize(wall_time)
    return wall_time.replace(tzinfo=tzinfo)


def build_timezone_index(
    definitions: dict[str, Timezone],
) -> dict[str, object]:
    """Create the ``tzinfo`` objects for the local definitions.

    The global :data:`~icalendar.timezone.tzp` cache is not used: every
    timezone is created directly from its VTIMEZONE component.

    Raises:
        ValueError: If a VTIMEZONE cannot be converted to a timezone.
    """
    from icalendar.timezone import tzp

    timezones: dict[str, object] = {}
    for tzid, component in definitions.items():
        try:
            timezones[tzid] = tzp.create_timezone(component)
        except Exception as e:  # noqa: PERF203
            raise ValueError(
                f"Cannot convert the VTIMEZONE for {tzid!r} to a timezone."
            ) from e
    return timezones


def resolve_timezone(tzid: str, timezones: dict[str, object]):
    """Resolve ``tzid`` against local definitions, then :mod:`zoneinfo`.

    Returns:
        The timezone object or ``None`` if the TZID is unknown.
    """
    if tzid in timezones:
        return timezones[tzid]
    import zoneinfo

    try:
        return zoneinfo.ZoneInfo(tzid)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return None


def _iter_datetime_cells(value, parent_tzid: str | None = None):
    """Yield ``(cell, tzid)`` DATE-TIME cells stored in a property value.

    A cell is a :class:`~icalendar.prop.vDDDTypes` instance.  A PERIOD value
    stores its two endpoints in the tuple of its ``.dt`` attribute.  PERIOD
    list items keep their TZID on the surrounding
    :class:`~icalendar.prop.vDDDLists` rather than on the cell itself, so the
    parent TZID is inherited.
    """
    if isinstance(value, list):
        for item in value:
            yield from _iter_datetime_cells(item, parent_tzid)
    elif isinstance(value, vDDDLists):
        list_tzid = value.params.get("TZID", parent_tzid)
        for item in value.dts:
            yield from _iter_datetime_cells(item, list_tzid)
    elif isinstance(value, vDDDTypes):
        yield value, value.params.get("TZID", parent_tzid)


def _is_tzid_datetime(cell, tzid: str | None) -> bool:
    """Whether the cell holds a local DATE-TIME with a TZID parameter."""
    return tzid is not None and (
        isinstance(cell.dt, datetime)
        or (isinstance(cell.dt, tuple) and isinstance(cell.dt[0], datetime))
    )


def iter_local_datetime_cells(calendar: Calendar):
    """Yield ``(cell, tzid)`` for TZID-bearing DATE-TIME values.

    Only direct VEVENT components and the properties named in
    :data:`LOCAL_DATETIME_PROPERTIES` are considered.  List items and the
    endpoints of PERIOD values are included.
    """
    for event in calendar.subcomponents:
        if event.name != "VEVENT":
            continue
        for name in LOCAL_DATETIME_PROPERTIES:
            if name not in event:
                continue
            for cell, tzid in _iter_datetime_cells(event[name]):
                if _is_tzid_datetime(cell, tzid):
                    yield cell, str(tzid)


def apply_timezone_resolution(
    calendar: Calendar,
    timezones: dict[str, object],
) -> None:
    """Bind the local DATE-TIME values of ``calendar`` to their timezone.

    Forward references are supported because the complete timezone index is
    built beforehand.

    Raises:
        ValueError: If a referenced TZID can neither be found locally nor in
            :mod:`zoneinfo`.
    """
    for cell, tzid in iter_local_datetime_cells(calendar):
        tzinfo = resolve_timezone(tzid, timezones)
        if tzinfo is None:
            raise ValueError(f"No timezone found for TZID {tzid!r}.")
        if isinstance(cell.dt, tuple):
            start, end_or_duration = cell.dt
            start = _localize(start.replace(tzinfo=None), tzinfo)
            if isinstance(end_or_duration, datetime):
                end_or_duration = _localize(
                    end_or_duration.replace(tzinfo=None), tzinfo
                )
            cell.dt = (start, end_or_duration)
        else:
            cell.dt = _localize(cell.dt.replace(tzinfo=None), tzinfo)


__all__ = [
    "LOCAL_DATETIME_PROPERTIES",
    "apply_timezone_resolution",
    "build_timezone_index",
    "iter_local_datetime_cells",
    "resolve_timezone",
    "validate_timezone_definitions",
]
