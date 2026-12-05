"""Local acknowledgment state for the alarms of a calendar.

Calendar software stores the acknowledgment of alarms in different
places, and some of it - Google Calendar, for example - uses the synced
``DTSTAMP`` property for it.  When such a calendar is synchronized,
reminders that were never confirmed locally can look acknowledged.
This module keeps the acknowledgment state of alarms in local, trusted
storage instead:

-   :meth:`Calendar.from_ical() <icalendar.cal.calendar.Calendar.from_ical>`
    with the ``local_alarm_state`` parameter enables local
    acknowledgment for a single ``VCALENDAR``.
-   :attr:`Calendar.alarms <icalendar.cal.calendar.Calendar.alarms>`
    computes the trigger times: ``times`` lists all of them, ``active``
    only those not acknowledged, yet.
-   :meth:`Calendar.acknowledge_alarm()
    <icalendar.cal.calendar.Calendar.acknowledge_alarm>` confirms one
    of these times locally.
-   :meth:`Calendar.export_alarm_state()
    <icalendar.cal.calendar.Calendar.export_alarm_state>` returns the
    local state, to store it away and hand back as ``local_alarm_state``
    the next time the calendar is opened.

Only the direct ``VALARM`` components of the direct ``VEVENT`` and
``VTODO`` children of the calendar take part, and ``RRULE`` is not
expanded.  ``DTSTAMP``, ``ACKNOWLEDGED``, ``X-MOZ-LASTACK`` and
``X-MOZ-SNOOZE-TIME`` neither trigger nor acknowledge alarms here, and
:meth:`to_ical() <icalendar.cal.component.Component.to_ical>` keeps
them untouched, because the local state never enters the iCalendar
data.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, NamedTuple

from icalendar.alarms import Alarms, AlarmTime
from icalendar.cal.alarm import Alarm
from icalendar.cal.event import Event
from icalendar.cal.todo import Todo
from icalendar.error import IncompleteComponent

if TYPE_CHECKING:
    from icalendar.cal.calendar import Calendar

UTC = timezone.utc

COMPONENT_NAMES = ("VEVENT", "VTODO")
"""The names of the components whose alarms take part."""

_TIMESTAMP_RE = re.compile(r"\A(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z\Z")


class AlarmStateEntry(NamedTuple):
    """One acknowledged alarm trigger in the local alarm state."""

    component: str
    """The name of the parent component: ``VEVENT`` or ``VTODO``."""

    parent_uid: str
    """The UID of the ``VEVENT`` or ``VTODO`` component."""

    alarm_uid: str
    """The UID of the ``VALARM`` inside its parent component."""

    trigger: str
    """The UTC trigger time in the format ``YYYYMMDDTHHMMSSZ``."""


class _ComputedAlarm(NamedTuple):
    """One validated alarm trigger of a calendar."""

    component: str
    parent_uid: str
    alarm_uid: str
    trigger: datetime
    parent: Event | Todo
    alarm: Alarm


def _format_trigger(trigger: datetime) -> str:
    """Format a timezone-aware datetime as ``YYYYMMDDTHHMMSSZ`` in UTC."""
    utc = trigger.astimezone(UTC)
    return (
        f"{utc.year:04d}{utc.month:02d}{utc.day:02d}"
        f"T{utc.hour:02d}{utc.minute:02d}{utc.second:02d}Z"
    )


def _parse_trigger(text: str) -> datetime:
    """Parse and validate a ``YYYYMMDDTHHMMSSZ`` timestamp."""
    match = _TIMESTAMP_RE.fullmatch(text)
    if match is None:
        raise ValueError(
            f"The trigger time {text!r} is not in the format YYYYMMDDTHHMMSSZ."
        )
    groups = match.groups()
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
    except ValueError:
        raise ValueError(
            f"The trigger time {text!r} is not a valid date and time."
        ) from None


def _validate_state_entry(entry: object, index: int) -> AlarmStateEntry:
    """Validate one entry of the local alarm state."""
    where = f"Entry {index} of the local alarm state"
    if not isinstance(entry, (list, tuple)) or len(entry) != 4:
        raise ValueError(
            f"{where} must be [component, parent UID, alarm UID, trigger], "
            f"not {entry!r}."
        )
    component, parent_uid, alarm_uid, trigger = entry
    if component not in COMPONENT_NAMES:
        raise ValueError(f"{where} must be VEVENT or VTODO, not {component!r}.")
    if not isinstance(parent_uid, str) or not parent_uid:
        raise ValueError(
            f"{where} must have a non-empty parent UID, not {parent_uid!r}."
        )
    if not isinstance(alarm_uid, str) or not alarm_uid:
        raise ValueError(f"{where} must have a non-empty alarm UID, not {alarm_uid!r}.")
    if not isinstance(trigger, str):
        raise ValueError(  # noqa: TRY004 - the contract requires ValueError
            f"{where} must have a trigger string, not {trigger!r}."
        )
    _parse_trigger(trigger)
    return AlarmStateEntry(component, parent_uid, alarm_uid, trigger)


def validate_alarm_state(state: Iterable[Sequence[str]]) -> list[AlarmStateEntry]:
    """Validate the local alarm state and return it deduplicated.

    Entries that do not match a current alarm trigger are kept, so they
    can match again when the calendar changes back.
    """
    if isinstance(state, (str, bytes)) or not isinstance(state, Iterable):
        raise ValueError(  # noqa: TRY004 - the contract requires ValueError
            "The local alarm state must be an iterable of "
            "[component, parent UID, alarm UID, trigger] entries, "
            f"not {state!r}."
        )
    entries = []
    seen = set()
    for index, entry in enumerate(state):
        validated = _validate_state_entry(entry, index)
        if validated not in seen:
            seen.add(validated)
            entries.append(validated)
    return entries


def _single_uid(
    component: Event | Todo | Alarm, property_names: tuple[str, ...], description: str
) -> str:
    """The single, non-empty UID of a component.

    Raises:
        ValueError: If the UID is missing, empty, or not a single value.
    """
    for name in property_names:
        value = component.get(name)
        if value is None:
            continue
        if isinstance(value, list):
            raise ValueError(  # noqa: TRY004 - the contract requires ValueError
                f"{description} must have a single UID, not {len(value)} {name} values."
            )
        uid = str(value)
        if not uid:
            raise ValueError(f"{description} must have a non-empty UID.")
        return uid
    raise ValueError(f"{description} must have a UID.")


def _alarm_trigger_times(parent: Event | Todo, alarm: Alarm) -> list[AlarmTime]:
    """Compute the trigger times of one alarm with the existing rules.

    This uses ``TRIGGER``, ``REPEAT`` and ``DURATION`` like
    :class:`~icalendar.alarms.Alarms` does, but ``DTSTAMP``,
    ``ACKNOWLEDGED``, ``X-MOZ-LASTACK`` and ``X-MOZ-SNOOZE-TIME`` do not
    take part.
    """
    alarms = Alarms()
    alarms.set_parent(parent)
    with contextlib.suppress(IncompleteComponent):
        alarms.set_start(parent.start)
    with contextlib.suppress(IncompleteComponent):
        alarms.set_end(parent.end)
    alarms.add_alarm(alarm)
    return alarms.times


def _validated_trigger(trigger: object, description: str) -> datetime:
    """A trigger must be a datetime with a timezone and whole seconds."""
    if (
        not isinstance(trigger, datetime)
        or trigger.tzinfo is None
        or trigger.utcoffset() is None
    ):
        raise ValueError(
            f"The trigger {trigger!r} of {description} must have a timezone."
        )
    if trigger.microsecond:
        raise ValueError(
            f"The trigger {trigger!r} of {description} must be a whole second."
        )
    return trigger


def compute_alarm_entries(calendar: Calendar) -> list[_ComputedAlarm]:
    """Compute and validate all alarm triggers of a calendar.

    Only the direct ``VALARM`` components of the direct ``VEVENT`` and
    ``VTODO`` children are considered, and ``RRULE`` is not expanded.

    Raises:
        ValueError: If a UID or a trigger does not conform to the rules.
    """
    entries = []
    seen_parents = set()
    for parent in calendar.subcomponents:
        if not isinstance(parent, (Event, Todo)):
            continue
        component = "VEVENT" if isinstance(parent, Event) else "VTODO"
        parent_uid = _single_uid(parent, ("UID",), f"The {component} component")
        if (component, parent_uid) in seen_parents:
            raise ValueError(
                f"The UID {parent_uid!r} is used by more than one {component}."
            )
        seen_parents.add((component, parent_uid))
        alarm_uids = set()
        parent_description = f"the {component} with UID {parent_uid!r}"
        for alarm in parent.subcomponents:
            if not isinstance(alarm, Alarm):
                continue
            alarm_uid = _single_uid(
                alarm, ("UID", "X-ALARMUID"), f"The VALARM in {parent_description}"
            )
            if alarm_uid in alarm_uids:
                raise ValueError(
                    f"The alarm UID {alarm_uid!r} is used by more than one "
                    f"VALARM in the {component} with UID {parent_uid!r}."
                )
            alarm_uids.add(alarm_uid)
            seen_instants = set()
            for alarm_time in _alarm_trigger_times(parent, alarm):
                trigger = _validated_trigger(
                    alarm_time.trigger,
                    f"the VALARM with UID {alarm_uid!r} in {parent_description}",
                )
                instant = trigger.astimezone(UTC)
                if instant in seen_instants:
                    continue  # the same VALARM counts only once per second
                seen_instants.add(instant)
                entries.append(
                    _ComputedAlarm(
                        component, parent_uid, alarm_uid, trigger, parent, alarm
                    )
                )
    return entries


class LocalAlarmTime(AlarmTime):
    """An :class:`~icalendar.alarms.AlarmTime` with local acknowledgment.

    The active state is a snapshot: it stays as it was when the time
    was computed, even if the alarm is acknowledged later on.
    """

    def __init__(
        self, alarm: Alarm, trigger: datetime, parent: Event | Todo, active: bool
    ):
        """Create an alarm time with a snapshot of its active state."""
        super().__init__(alarm, trigger, parent=parent)
        self._active = active

    def is_active(self) -> bool:
        """Whether this alarm time was active when it was computed."""
        return self._active


class LocalAlarms:
    """The alarm times of a calendar with local acknowledgment.

    This is the result of
    :attr:`Calendar.alarms <icalendar.cal.calendar.Calendar.alarms>`
    when the calendar was opened with ``local_alarm_state``.
    """

    def __init__(self, times: list[LocalAlarmTime]):
        """Create with the computed alarm times."""
        self._times = times

    @property
    def times(self) -> list[LocalAlarmTime]:
        """All trigger times of the alarms, acknowledged or not."""
        return list(self._times)

    @property
    def active(self) -> list[LocalAlarmTime]:
        """The trigger times that are not acknowledged, yet."""
        return [time for time in self._times if time.is_active()]


def _local_alarm_state(calendar: Calendar) -> list[AlarmStateEntry]:
    """The local alarm state of the calendar.

    Raises:
        ValueError: If the calendar was not opened with ``local_alarm_state``.
    """
    state = getattr(calendar, "_local_alarm_state", None)
    if state is None:
        raise ValueError(
            "This calendar does not use a local alarm state. "
            "Open it with Calendar.from_ical(ics, local_alarm_state=...) "
            "to enable local acknowledgment of alarms."
        )
    return state


def enable_local_alarm_state(
    calendar: Calendar, state: Iterable[Sequence[str]]
) -> None:
    """Enable local alarm acknowledgment on a calendar."""
    calendar._local_alarm_state = validate_alarm_state(state)  # noqa: SLF001


def compute_local_alarms(calendar: Calendar) -> LocalAlarms:
    """Compute the alarm times of a calendar with local acknowledgment."""
    state = _local_alarm_state(calendar)
    acknowledged = set(state)
    times = []
    for entry in compute_alarm_entries(calendar):
        key = AlarmStateEntry(
            entry.component,
            entry.parent_uid,
            entry.alarm_uid,
            _format_trigger(entry.trigger),
        )
        times.append(
            LocalAlarmTime(
                entry.alarm, entry.trigger, entry.parent, key not in acknowledged
            )
        )
    return LocalAlarms(times)


def export_alarm_state(calendar: Calendar) -> list[list[str]]:
    """Return the local alarm state as an independent list.

    Each entry is ``[component, parent UID, alarm UID, trigger]`` with
    the UTC trigger time in the format ``YYYYMMDDTHHMMSSZ``.
    """
    return [list(entry) for entry in _local_alarm_state(calendar)]


def acknowledge_alarm(calendar: Calendar, alarm_time: AlarmTime) -> bool:
    """Acknowledge one alarm time of the calendar locally.

    Parameters:
        calendar: The calendar opened with ``local_alarm_state``.
        alarm_time: An :class:`~icalendar.alarms.AlarmTime` obtained
            from this calendar's ``alarms.times``.

    Returns:
        ``True`` if this is a new acknowledgment, ``False`` if the
        alarm time was already acknowledged.

    Raises:
        ValueError: If the alarm time does not point to a current
            trigger of this calendar.
    """
    state = _local_alarm_state(calendar)
    if not isinstance(alarm_time, AlarmTime):
        raise ValueError(  # noqa: TRY004 - the contract requires ValueError
            "acknowledge_alarm() takes an AlarmTime from this calendar's "
            f"alarms.times, not {alarm_time!r}."
        )
    parent = alarm_time.parent
    trigger = alarm_time.trigger
    if (
        parent is None
        or not isinstance(trigger, datetime)
        or trigger.tzinfo is None
        or trigger.utcoffset() is None
    ):
        raise ValueError(
            "This alarm time does not point to a trigger of this calendar."
        )
    for entry in compute_alarm_entries(calendar):
        if (
            entry.parent is parent
            and entry.alarm is alarm_time.alarm
            and entry.trigger == trigger
        ):
            key = AlarmStateEntry(
                entry.component,
                entry.parent_uid,
                entry.alarm_uid,
                _format_trigger(entry.trigger),
            )
            if key in state:
                return False
            state.append(key)
            return True
    raise ValueError("This alarm time is not a current trigger of this calendar.")


__all__ = [
    "COMPONENT_NAMES",
    "AlarmStateEntry",
    "LocalAlarmTime",
    "LocalAlarms",
    "acknowledge_alarm",
    "compute_alarm_entries",
    "compute_local_alarms",
    "enable_local_alarm_state",
    "export_alarm_state",
    "validate_alarm_state",
]
