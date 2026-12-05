"""Test the local alarm state of a calendar.

Synced properties like DTSTAMP must not acknowledge alarms.
Instead, the acknowledgment state is kept in local, trusted storage:

- ``Calendar.from_ical(ics, local_alarm_state=...)`` enables it.
- ``calendar.alarms.times`` lists all triggers, ``.active`` the open ones.
- ``calendar.acknowledge_alarm(alarm_time)`` confirms one trigger.
- ``calendar.export_alarm_state()`` returns the state to store locally.
"""

from datetime import datetime, timedelta, timezone

import pytest

from icalendar import Alarm, Calendar, Component, Event
from icalendar.alarms import AlarmTime

UTC = timezone.utc

ICS_TEMPLATE = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
{components}END:VCALENDAR
"""


def event_ics(
    uid="event-1",
    dtstart="DTSTART:20241202T100000Z",
    extra="",
    alarms=None,
):
    """Create a VEVENT snippet with alarms."""
    alarms_ics = "".join(
        alarm_ics(**alarm) for alarm in (alarms if alarms is not None else [{}])
    )
    return (
        "BEGIN:VEVENT\n"
        f"UID:{uid}\n"
        "DTSTAMP:20240101T000000Z\n"
        f"{dtstart}\n"
        "DTEND:20241202T110000Z\n"
        f"{extra}"
        f"{alarms_ics}"
        "END:VEVENT\n"
    )


def alarm_ics(uid="alarm-1", trigger="TRIGGER:-PT15M", extra=""):
    """Create a VALARM snippet."""
    return f"BEGIN:VALARM\nUID:{uid}\nACTION:DISPLAY\n{trigger}\n{extra}END:VALARM\n"


def todo_ics(uid="todo-1", extra="", alarms=None):
    """Create a VTODO snippet with alarms."""
    alarms_ics = "".join(
        alarm_ics(**alarm) for alarm in (alarms if alarms is not None else [{}])
    )
    return (
        "BEGIN:VTODO\n"
        f"UID:{uid}\n"
        "DTSTAMP:20240101T000000Z\n"
        "DTSTART:20241202T100000Z\n"
        f"{extra}"
        f"{alarms_ics}"
        "END:VTODO\n"
    )


def make_ics(*components):
    """Create a calendar from component snippets."""
    return ICS_TEMPLATE.format(components="".join(components))


def make_calendar(*components, state=()):
    """Create a calendar with a local alarm state."""
    return Calendar.from_ical(make_ics(*components), local_alarm_state=list(state))


@pytest.fixture
def calendar():
    """A calendar with one event and one alarm, local state enabled."""
    return make_calendar(event_ics())


class TestEnabling:
    """Enable the local alarm state via Calendar.from_ical."""

    def test_not_enabled_by_default(self):
        calendar = Calendar.from_ical(make_ics(event_ics()))
        with pytest.raises(ValueError, match="local alarm state"):
            calendar.alarms

    def test_not_enabled_with_none(self):
        calendar = Calendar.from_ical(make_ics(event_ics()), local_alarm_state=None)
        with pytest.raises(ValueError, match="local alarm state"):
            calendar.alarms

    def test_export_not_enabled(self):
        calendar = Calendar.from_ical(make_ics(event_ics()))
        with pytest.raises(ValueError, match="local alarm state"):
            calendar.export_alarm_state()

    def test_acknowledge_not_enabled(self):
        calendar = Calendar.from_ical(make_ics(event_ics()))
        alarm_time = calendar.events[0].alarms.times[0]
        with pytest.raises(ValueError, match="local alarm state"):
            calendar.acknowledge_alarm(alarm_time)

    def test_enabled_with_empty_list(self):
        calendar = make_calendar(event_ics())
        assert len(calendar.alarms.times) == 1
        assert calendar.export_alarm_state() == []

    def test_not_with_multiple(self):
        with pytest.raises(ValueError, match="single VCALENDAR"):
            Calendar.from_ical(
                make_ics(event_ics()), multiple=True, local_alarm_state=[]
            )

    def test_not_with_public_busy(self):
        with pytest.raises(ValueError, match="single VCALENDAR"):
            Calendar.from_ical(b"whatever", public_busy=True, local_alarm_state=[])

    def test_two_vcalendars_are_still_rejected(self):
        ics = make_ics(event_ics()) + make_ics(event_ics())
        with pytest.raises(ValueError, match="multiple components"):
            Calendar.from_ical(ics, local_alarm_state=[])

    def test_not_a_vcalendar(self):
        """The feature is limited to a single VCALENDAR."""
        with pytest.raises(ValueError, match="single VCALENDAR"):
            Calendar.from_ical(
                "BEGIN:VEVENT\nUID:e1\nEND:VEVENT\n", local_alarm_state=[]
            )

    def test_forward_referenced_vtimezone(self):
        """The state is also attached when VTIMEZONEs are resolved again."""
        ics = make_ics(
            "BEGIN:VEVENT\n"
            "UID:event-1\n"
            "DTSTAMP:20240101T000000Z\n"
            "DTSTART;TZID=custom_Europe/Zurich:20241202T100000\n"
            f"{alarm_ics()}"
            "END:VEVENT\n"
            "BEGIN:VTIMEZONE\n"
            "TZID:custom_Europe/Zurich\n"
            "BEGIN:STANDARD\n"
            "DTSTART:19670101T000000\n"
            "TZOFFSETFROM:+0100\n"
            "TZOFFSETTO:+0100\n"
            "END:STANDARD\n"
            "END:VTIMEZONE\n"
        )
        calendar = Calendar.from_ical(ics, local_alarm_state=[])
        (alarm_time,) = calendar.alarms.times
        assert alarm_time.trigger == datetime(2024, 12, 2, 8, 45, tzinfo=UTC)
        calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == [
            ["VEVENT", "event-1", "alarm-1", "20241202T084500Z"]
        ]


class TestStateValidation:
    """Invalid local alarm state raises a ValueError."""

    @pytest.mark.parametrize(
        "state",
        [
            42,  # not iterable
            "VEVENT",  # a string is not a state
            b"VEVENT",  # bytes are not a state
            [["VEVENT"]],  # too short
            [["VEVENT", "a", "b"]],  # too short
            [["VEVENT", "a", "b", "20240101T000000Z", "x"]],  # too long
            ["VEVT"],  # entry is a string
            [{"a": 1, "b": 2, "c": 3, "d": 4}],  # entry is a dict
            [["vevent", "a", "b", "20240101T000000Z"]],  # lowercase component
            [["VJOURNAL", "a", "b", "20240101T000000Z"]],  # wrong component
            [["VEVENT", "", "b", "20240101T000000Z"]],  # empty parent UID
            [["VEVENT", "a", "", "20240101T000000Z"]],  # empty alarm UID
            [["VEVENT", None, "b", "20240101T000000Z"]],  # no parent UID
            [["VEVENT", "a", "b", None]],  # no trigger
            [["VEVENT", 1, "b", "20240101T000000Z"]],  # UID not a string
            [["VEVENT", "a", "b", 20240101]],  # trigger not a string
            [["VEVENT", "a", "b", "2024-01-01T00:00:00Z"]],  # not the format
            [["VEVENT", "a", "b", "20240101T000000"]],  # Z missing
            [["VEVENT", "a", "b", "20240101T000000z"]],  # lowercase z
            [["VEVENT", "a", "b", "20240101T000000Z "]],  # trailing space
            [["VEVENT", "a", "b", "20241301T000000Z"]],  # month 13
            [["VEVENT", "a", "b", "20240230T000000Z"]],  # February 30th
            [["VEVENT", "a", "b", "20240101T246060Z"]],  # no such time
        ],
    )
    def test_invalid_state(self, state):
        with pytest.raises(ValueError):
            Calendar.from_ical(make_ics(event_ics()), local_alarm_state=state)

    def test_state_is_deduplicated(self):
        entry = ["VEVENT", "event-1", "alarm-1", "20241202T094500Z"]
        calendar = make_calendar(event_ics(), state=[entry, list(entry)])
        assert calendar.export_alarm_state() == [entry]

    def test_unmatched_entries_are_kept(self):
        entry = ["VTODO", "no-such-todo", "no-such-alarm", "20240101T000000Z"]
        calendar = make_calendar(event_ics(), state=[entry])
        assert calendar.export_alarm_state() == [entry]
        assert len(calendar.alarms.active) == 1

    def test_matching_entry_acknowledges(self):
        entry = ["VEVENT", "event-1", "alarm-1", "20241202T094500Z"]
        calendar = make_calendar(event_ics(), state=[entry])
        assert calendar.alarms.active == []
        assert len(calendar.alarms.times) == 1


class TestComputation:
    """The trigger times are computed with the existing rules."""

    def test_trigger_relative_to_start(self, calendar):
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 2, 9, 45, tzinfo=UTC)
        ]

    def test_trigger_relative_to_end(self):
        calendar = make_calendar(
            event_ics(alarms=[{"trigger": "TRIGGER;RELATED=END:PT15M"}])
        )
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 2, 11, 15, tzinfo=UTC)
        ]

    def test_absolute_trigger(self):
        calendar = make_calendar(
            event_ics(alarms=[{"trigger": "TRIGGER;VALUE=DATE-TIME:20241202T080000Z"}])
        )
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 2, 8, 0, tzinfo=UTC)
        ]

    def test_repeat_and_duration(self):
        calendar = make_calendar(
            event_ics(
                alarms=[
                    {"trigger": "TRIGGER:-PT15M", "extra": "REPEAT:2\nDURATION:PT5M\n"}
                ]
            )
        )
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 2, 9, 45, tzinfo=UTC),
            datetime(2024, 12, 2, 9, 50, tzinfo=UTC),
            datetime(2024, 12, 2, 9, 55, tzinfo=UTC),
        ]

    def test_same_second_counts_only_once(self):
        """A zero DURATION repeats the alarm at the same second."""
        calendar = make_calendar(
            event_ics(
                alarms=[
                    {"trigger": "TRIGGER:-PT15M", "extra": "REPEAT:2\nDURATION:PT0S\n"}
                ]
            )
        )
        assert len(calendar.alarms.times) == 1

    def test_repeat_without_duration_is_ignored(self):
        calendar = make_calendar(
            event_ics(alarms=[{"trigger": "TRIGGER:-PT15M", "extra": "REPEAT:3\n"}])
        )
        assert len(calendar.alarms.times) == 1

    def test_rrule_is_not_expanded(self):
        calendar = make_calendar(event_ics(extra="RRULE:FREQ=DAILY;COUNT=5\n"))
        assert len(calendar.alarms.times) == 1

    def test_todo_alarms_are_computed(self):
        calendar = make_calendar(todo_ics())
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 2, 9, 45, tzinfo=UTC)
        ]

    def test_todo_alarm_relative_to_due(self):
        calendar = make_calendar(
            todo_ics(
                extra="DUE:20241203T120000Z\n",
                alarms=[{"trigger": "TRIGGER;RELATED=END:-PT30M"}],
            )
        )
        assert [t.trigger for t in calendar.alarms.times] == [
            datetime(2024, 12, 3, 11, 30, tzinfo=UTC)
        ]

    def test_trigger_in_timezone_is_utc_in_state(self):
        calendar = make_calendar(
            event_ics(dtstart="DTSTART;TZID=Europe/Berlin:20241202T100000")
        )
        (alarm_time,) = calendar.alarms.times
        assert calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == [
            ["VEVENT", "event-1", "alarm-1", "20241202T084500Z"]
        ]

    def test_several_components_and_alarms(self):
        calendar = make_calendar(
            event_ics(uid="e1", alarms=[{"uid": "a1"}, {"uid": "a2"}]),
            event_ics(uid="e2"),
            todo_ics(uid="t1"),
        )
        assert len(calendar.alarms.times) == 4
        calendar.acknowledge_alarm(calendar.alarms.times[1])
        assert [str(t.alarm.uid) for t in calendar.alarms.active] == [
            "a1",
            "alarm-1",
            "alarm-1",
        ]

    def test_only_direct_valarms_count(self):
        """A VALARM that is not a direct child of the VEVENT is ignored."""
        calendar = make_calendar(event_ics())
        event = calendar.events[0]
        wrapper = Component()
        wrapper.name = "X-WRAPPER"
        alarm = Alarm()
        alarm.add("UID", "nested-alarm")
        alarm.add("ACTION", "DISPLAY")
        alarm.add("TRIGGER", timedelta(minutes=-5))
        wrapper.add_component(alarm)
        event.add_component(wrapper)
        assert [t.alarm.uid for t in calendar.alarms.times] == ["alarm-1"]

    def test_only_direct_events_and_todos_count(self):
        """A VEVENT that is not a direct child of the calendar is ignored."""
        calendar = make_calendar(event_ics())
        inner = Event()
        inner.add("UID", "inner-event")
        inner.add("DTSTART", datetime(2024, 12, 2, 12, 0, tzinfo=UTC))
        alarm = Alarm()
        alarm.add("UID", "inner-alarm")
        alarm.add("ACTION", "DISPLAY")
        alarm.add("TRIGGER", timedelta(minutes=-5))
        inner.add_component(alarm)
        calendar.events[0].add_component(inner)
        calendar.add_component(alarm)  # not inside a VEVENT or VTODO
        assert [t.alarm.uid for t in calendar.alarms.times] == ["alarm-1"]

    def test_alarm_without_trigger_is_skipped(self):
        calendar = make_calendar(
            event_ics(alarms=[{"uid": "a1"}, {"uid": "a2", "trigger": ""}])
        )
        assert [t.alarm.uid for t in calendar.alarms.times] == ["a1"]


class TestSyncedPropertiesAreIgnored:
    """DTSTAMP and friends neither trigger nor acknowledge alarms."""

    def test_google_calendar_dtstamp(self):
        """Google Calendar acknowledges with DTSTAMP: the local state does not."""
        ics = make_ics(event_ics()).replace(
            "DTSTAMP:20240101T000000Z", "DTSTAMP:20241202T120000Z"
        )
        assert Calendar.from_ical(ics).events[0].alarms.active == []
        calendar = Calendar.from_ical(ics, local_alarm_state=[])
        assert len(calendar.alarms.active) == 1

    def test_acknowledged_property_is_ignored(self):
        calendar = make_calendar(
            event_ics(
                alarms=[{"extra": "ACKNOWLEDGED:20241202T120000Z\n"}],
            )
        )
        assert len(calendar.alarms.active) == 1

    def test_x_moz_lastack_is_ignored(self):
        calendar = make_calendar(event_ics(extra="X-MOZ-LASTACK:20241202T120000Z\n"))
        assert len(calendar.alarms.active) == 1

    def test_x_moz_snooze_time_is_ignored(self):
        calendar = make_calendar(
            event_ics(extra="X-MOZ-SNOOZE-TIME:20241202T120000Z\n")
        )
        times = calendar.alarms.times
        assert len(times) == 1
        assert times[0].trigger == datetime(2024, 12, 2, 9, 45, tzinfo=UTC)
        assert len(calendar.alarms.active) == 1

    def test_to_ical_preserves_the_fields(self):
        """Acknowledging alarms locally does not change the iCalendar data."""
        ics = make_ics(
            event_ics(
                extra="X-MOZ-LASTACK:20241202T120000Z\n"
                "X-MOZ-SNOOZE-TIME:20241202T120000Z\n",
                alarms=[{"extra": "ACKNOWLEDGED:20241202T120000Z\n"}],
            )
        )
        calendar = Calendar.from_ical(ics, local_alarm_state=[])
        calendar.acknowledge_alarm(calendar.alarms.times[0])
        assert calendar.to_ical() == Calendar.from_ical(ics).to_ical()


class TestUidRules:
    """UIDs must be single, non-empty strings and unique in their scope."""

    def test_duplicate_event_uid(self):
        calendar = make_calendar(event_ics(uid="same"), event_ics(uid="same"))
        with pytest.raises(ValueError, match="more than one VEVENT"):
            calendar.alarms

    def test_duplicate_todo_uid(self):
        calendar = make_calendar(todo_ics(uid="same"), todo_ics(uid="same"))
        with pytest.raises(ValueError, match="more than one VTODO"):
            calendar.alarms

    def test_same_uid_for_event_and_todo_is_fine(self):
        calendar = make_calendar(event_ics(uid="shared"), todo_ics(uid="shared"))
        assert len(calendar.alarms.times) == 2
        for alarm_time in calendar.alarms.times:
            assert calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == [
            ["VEVENT", "shared", "alarm-1", "20241202T094500Z"],
            ["VTODO", "shared", "alarm-1", "20241202T094500Z"],
        ]

    def test_duplicate_alarm_uid_in_one_parent(self):
        calendar = make_calendar(event_ics(alarms=[{"uid": "a1"}, {"uid": "a1"}]))
        with pytest.raises(ValueError, match="more than one VALARM"):
            calendar.alarms

    def test_same_alarm_uid_in_different_parents_is_fine(self):
        calendar = make_calendar(event_ics(uid="e1"), event_ics(uid="e2"))
        assert len(calendar.alarms.times) == 2

    def test_event_without_uid(self):
        calendar = make_calendar(event_ics().replace("UID:event-1\n", ""))
        with pytest.raises(ValueError, match="must have a UID"):
            calendar.alarms

    def test_event_with_empty_uid(self):
        calendar = make_calendar(event_ics(uid=""))
        with pytest.raises(ValueError, match="non-empty UID"):
            calendar.alarms

    def test_event_with_two_uids(self):
        calendar = make_calendar(
            event_ics().replace("UID:event-1\n", "UID:event-1\nUID:other\n")
        )
        with pytest.raises(ValueError, match="single UID"):
            calendar.alarms

    def test_alarm_without_uid(self):
        calendar = make_calendar(event_ics(alarms=[{}]).replace("UID:alarm-1\n", ""))
        with pytest.raises(ValueError, match="must have a UID"):
            calendar.alarms

    def test_alarm_with_empty_uid(self):
        calendar = make_calendar(event_ics(alarms=[{"uid": ""}]))
        with pytest.raises(ValueError, match="non-empty UID"):
            calendar.alarms

    def test_alarm_with_two_uids(self):
        calendar = make_calendar(
            event_ics().replace("UID:alarm-1\n", "UID:alarm-1\nUID:alarm-2\n")
        )
        with pytest.raises(ValueError, match="single UID"):
            calendar.alarms

    def test_alarm_uid_from_x_alarmuid(self):
        calendar = make_calendar(
            event_ics().replace("UID:alarm-1\n", "X-ALARMUID:alarm-x\n")
        )
        (alarm_time,) = calendar.alarms.times
        calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == [
            ["VEVENT", "event-1", "alarm-x", "20241202T094500Z"]
        ]


class TestTriggerRules:
    """Triggers must be datetimes with a timezone and whole seconds."""

    def test_floating_dtstart(self):
        calendar = make_calendar(event_ics(dtstart="DTSTART:20241202T100000"))
        with pytest.raises(ValueError, match="must have a timezone"):
            calendar.alarms

    def test_date_dtstart(self):
        calendar = make_calendar(
            event_ics(
                dtstart="DTSTART;VALUE=DATE:20241202",
            ).replace("DTEND:20241202T110000Z\n", "")
        )
        with pytest.raises(ValueError, match="must have a timezone"):
            calendar.alarms

    def test_floating_absolute_trigger(self):
        calendar = make_calendar(
            event_ics(alarms=[{"trigger": "TRIGGER;VALUE=DATE-TIME:20241202T080000"}])
        )
        with pytest.raises(ValueError, match="must have a timezone"):
            calendar.alarms

    def test_trigger_with_microseconds(self):
        calendar = make_calendar(event_ics())
        calendar.events[0].DTSTART = datetime(2024, 12, 2, 10, 0, 0, 123456, tzinfo=UTC)
        with pytest.raises(ValueError, match="whole second"):
            calendar.alarms

    def test_missing_dtstart_for_relative_alarm(self):
        calendar = make_calendar(
            event_ics(dtstart="").replace("DTEND:20241202T110000Z\n", "")
        )
        with pytest.raises(ValueError):
            calendar.alarms

    def test_todo_without_dtstart_but_absolute_alarm(self):
        """An absolute alarm does not need a DTSTART."""
        calendar = make_calendar(
            todo_ics(
                alarms=[{"trigger": "TRIGGER;VALUE=DATE-TIME:20241202T080000Z"}]
            ).replace("DTSTART:20241202T100000Z\n", "")
        )
        assert len(calendar.alarms.times) == 1


class TestAcknowledge:
    """calendar.acknowledge_alarm() confirms triggers locally."""

    def test_acknowledge_returns_true_then_false(self, calendar):
        (alarm_time,) = calendar.alarms.times
        assert calendar.acknowledge_alarm(alarm_time) is True
        assert calendar.acknowledge_alarm(alarm_time) is False

    def test_acknowledge_removes_from_active(self, calendar):
        (alarm_time,) = calendar.alarms.times
        assert [t.trigger for t in calendar.alarms.active] == [alarm_time.trigger]
        calendar.acknowledge_alarm(alarm_time)
        assert calendar.alarms.active == []
        assert len(calendar.alarms.times) == 1

    def test_acknowledge_only_one_of_two(self):
        calendar = make_calendar(event_ics(alarms=[{"uid": "a1"}, {"uid": "a2"}]))
        first, second = calendar.alarms.times
        calendar.acknowledge_alarm(first)
        assert [t.alarm.uid for t in calendar.alarms.active] == ["a2"]
        calendar.acknowledge_alarm(second)
        assert calendar.alarms.active == []

    def test_fetched_alarm_time_keeps_its_state(self, calendar):
        (alarm_time,) = calendar.alarms.times
        assert alarm_time.is_active()
        calendar.acknowledge_alarm(alarm_time)
        assert alarm_time.is_active()  # snapshot unchanged
        assert not calendar.alarms.times[0].is_active()  # new computation

    @pytest.mark.parametrize("target", [None, "alarm", 42, []])
    def test_acknowledge_something_else(self, calendar, target):
        with pytest.raises(ValueError, match="AlarmTime"):
            calendar.acknowledge_alarm(target)
        assert calendar.export_alarm_state() == []

    def test_acknowledge_alarm_time_of_another_calendar(self, calendar):
        other = make_calendar(event_ics())
        with pytest.raises(ValueError, match="not a current trigger"):
            calendar.acknowledge_alarm(other.alarms.times[0])
        assert calendar.export_alarm_state() == []

    def test_acknowledge_after_alarm_was_removed(self, calendar):
        (alarm_time,) = calendar.alarms.times
        alarm_time.parent.subcomponents.remove(alarm_time.alarm)
        with pytest.raises(ValueError, match="not a current trigger"):
            calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == []

    def test_acknowledge_after_parent_was_removed(self, calendar):
        (alarm_time,) = calendar.alarms.times
        calendar.subcomponents.remove(alarm_time.parent)
        with pytest.raises(ValueError, match="not a current trigger"):
            calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == []

    def test_acknowledge_after_trigger_moved(self, calendar):
        (alarm_time,) = calendar.alarms.times
        calendar.events[0].DTSTART = datetime(2024, 12, 2, 12, 0, tzinfo=UTC)
        with pytest.raises(ValueError, match="not a current trigger"):
            calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == []

    def test_acknowledge_with_broken_uids(self, calendar):
        (alarm_time,) = calendar.alarms.times
        calendar.events[0].add("UID", "a-second-uid")
        with pytest.raises(ValueError, match="single UID"):
            calendar.acknowledge_alarm(alarm_time)
        assert calendar.export_alarm_state() == []

    def test_acknowledge_alarm_time_without_parent(self, calendar):
        alarm_time = AlarmTime(Alarm(), datetime(2024, 12, 2, 9, 45, tzinfo=UTC))
        with pytest.raises(ValueError, match="does not point to a trigger"):
            calendar.acknowledge_alarm(alarm_time)

    def test_acknowledge_naive_trigger(self, calendar):
        alarm_time = AlarmTime(
            Alarm(), datetime(2024, 12, 2, 9, 45), parent=calendar.events[0]
        )
        with pytest.raises(ValueError, match="does not point to a trigger"):
            calendar.acknowledge_alarm(alarm_time)


class TestStateIsKept:
    """The acknowledgments survive reordering and reopening."""

    def test_reopen_with_exported_state(self, calendar):
        calendar.acknowledge_alarm(calendar.alarms.times[0])
        state = calendar.export_alarm_state()
        reopened = Calendar.from_ical(calendar.to_ical(), local_alarm_state=state)
        assert reopened.alarms.active == []
        assert reopened.export_alarm_state() == state

    def test_reordered_components_keep_acknowledgments(self):
        calendar = make_calendar(
            event_ics(uid="e1"), event_ics(uid="e2"), todo_ics(uid="t1")
        )
        calendar.acknowledge_alarm(calendar.alarms.times[0])
        calendar.acknowledge_alarm(calendar.alarms.times[2])
        calendar.subcomponents.reverse()
        assert [t.parent.uid for t in calendar.alarms.active] == ["e2"]

    def test_moved_alarm_needs_new_acknowledgment(self, calendar):
        """After a DTSTART change, moved alarms are active again."""
        (alarm_time,) = calendar.alarms.times
        calendar.acknowledge_alarm(alarm_time)
        assert calendar.alarms.active == []
        calendar.events[0].DTSTART = datetime(2024, 12, 2, 12, 0, tzinfo=UTC)
        (moved,) = calendar.alarms.times
        assert moved.trigger == datetime(2024, 12, 2, 11, 45, tzinfo=UTC)
        assert [t.trigger for t in calendar.alarms.active] == [moved.trigger]
        # the old entry stays as an unmatched record
        assert calendar.export_alarm_state() == [
            ["VEVENT", "event-1", "alarm-1", "20241202T094500Z"]
        ]

    def test_unmoved_alarm_stays_acknowledged(self):
        """An absolute alarm does not move with DTSTART."""
        calendar = make_calendar(
            event_ics(
                alarms=[
                    {"uid": "relative"},
                    {
                        "uid": "absolute",
                        "trigger": "TRIGGER;VALUE=DATE-TIME:20241202T080000Z",
                    },
                ]
            )
        )
        for alarm_time in calendar.alarms.times:
            calendar.acknowledge_alarm(alarm_time)
        assert calendar.alarms.active == []
        calendar.events[0].DTSTART = datetime(2024, 12, 2, 12, 0, tzinfo=UTC)
        assert [t.alarm.uid for t in calendar.alarms.active] == ["relative"]

    def test_export_is_an_independent_list(self, calendar):
        calendar.acknowledge_alarm(calendar.alarms.times[0])
        state = calendar.export_alarm_state()
        state.append(["VEVENT", "x", "y", "20240101T000000Z"])
        state[0][0] = "MUTATED"
        assert calendar.export_alarm_state() == [
            ["VEVENT", "event-1", "alarm-1", "20241202T094500Z"]
        ]

    def test_imported_state_is_copied(self):
        state = [["VEVENT", "event-1", "alarm-1", "20241202T094500Z"]]
        calendar = make_calendar(event_ics(), state=state)
        state.clear()
        assert calendar.alarms.active == []

    def test_roundtrip(self):
        entries = [
            ["VEVENT", "event-1", "alarm-1", "20241202T094500Z"],
            ["VTODO", "todo-1", "alarm-1", "20241202T094500Z"],
            ["VEVENT", "gone", "gone", "20240101T000000Z"],
        ]
        calendar = make_calendar(event_ics(), todo_ics(), state=entries)
        assert calendar.export_alarm_state() == entries
        reopened = Calendar.from_ical(
            calendar.to_ical(), local_alarm_state=calendar.export_alarm_state()
        )
        assert reopened.export_alarm_state() == entries
        assert reopened.alarms.active == []
