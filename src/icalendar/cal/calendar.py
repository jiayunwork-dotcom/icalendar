""":rfc:`5545` iCalendar component."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast, overload

from icalendar.attr import (
    CONCEPTS_TYPE_SETTER,
    LINKS_TYPE_SETTER,
    RELATED_TO_TYPE_SETTER,
    categories_property,
    images_property,
    multi_language_text_property,
    single_string_property,
    source_property,
    uid_property,
    url_property,
)
from icalendar.cal.component import Component
from icalendar.cal.examples import get_example
from icalendar.cal.timezone import Timezone
from icalendar.error import IncompleteComponent
from icalendar.timezone.isolated import (
    apply_timezone_resolution,
    build_timezone_index,
    iter_local_datetime_cells,
    validate_timezone_definitions,
)
from icalendar.version import __version__

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import date

    from icalendar.cal.availability import Availability
    from icalendar.cal.event import Event
    from icalendar.cal.free_busy import FreeBusy
    from icalendar.cal.journal import Journal
    from icalendar.cal.todo import Todo


class Calendar(Component):
    """
        The "VCALENDAR" object is a collection of calendar information.
        This information can include a variety of components, such as
        "VEVENT", "VTODO", "VJOURNAL", "VFREEBUSY", "VTIMEZONE", or any
        other type of calendar component.

    Examples:
        Create a new Calendar:

            >>> from icalendar import Calendar
            >>> calendar = Calendar.new(name="My Calendar")
            >>> print(calendar.calendar_name)
            My Calendar

    """

    name = "VCALENDAR"
    canonical_order = (
        "VERSION",
        "PRODID",
        "CALSCALE",
        "METHOD",
        "DESCRIPTION",
        "X-WR-CALDESC",
        "NAME",
        "X-WR-CALNAME",
    )
    required = (
        "PRODID",
        "VERSION",
    )
    singletons = (
        "PRODID",
        "VERSION",
        "CALSCALE",
        "METHOD",
        "COLOR",  # RFC 7986
    )
    multiple = (
        "CATEGORIES",  # RFC 7986
        "DESCRIPTION",  # RFC 7986
        "NAME",  # RFC 7986
    )

    def __init__(self, *args, **kwargs):
        """Create an empty calendar."""
        super().__init__(*args, **kwargs)
        # State of the isolated-timezone import.  Calendars created directly
        # (rather than imported with isolated_timezones=True) keep these
        # defaults and reject replace_timezone().
        self._isolated_timezones: bool = False
        self._isolated_timezone_definitions: dict[str, Timezone] = {}
        self._replaced_timezones: set[str] = set()

    @classmethod
    def example(cls, name: str = "example") -> Calendar:
        """Return the calendar example with the given name."""
        return cls.from_ical(get_example("calendars", name))

    @overload
    @classmethod
    def from_ical(
        cls,
        st: bytes | str,
        multiple: Literal[False] = False,
        *,
        isolated_timezones: Literal[True],
        public_busy: Literal[False] = False,
    ) -> Calendar: ...

    @overload
    @classmethod
    def from_ical(
        cls,
        st: bytes | str | Path,
        multiple: Literal[False] = False,
        *,
        isolated_timezones: Literal[False] = False,
        public_busy: Literal[False] = False,
    ) -> Calendar: ...

    @overload
    @classmethod
    def from_ical(
        cls,
        st: bytes | str | Path,
        multiple: Literal[True],
        *,
        isolated_timezones: Literal[False] = False,
        public_busy: Literal[False] = False,
    ) -> list[Calendar]: ...

    @overload
    @classmethod
    def from_ical(
        cls,
        st: bytes,
        multiple: Literal[False] = False,
        *,
        public_busy: Literal[True],
    ) -> Calendar: ...

    @classmethod
    def from_ical(
        cls,
        st: bytes | str | Path,
        multiple: bool = False,
        *,
        isolated_timezones: bool = False,
        public_busy: bool = False,
    ) -> Calendar | list[Calendar]:
        """Parse iCalendar data into Calendar instances.

        Wraps :meth:`Component.from_ical()
        <icalendar.cal.component.Component.from_ical>` with timezone
        forward-reference resolution and VTIMEZONE caching.

        Parameters:
            st: iCalendar data as bytes or string, or a path to an iCalendar
                file as :class:`pathlib.Path` or string.
            multiple: If ``True``, returns list. If ``False``, returns single
                calendar.
            isolated_timezones: If ``True``, resolve the TZID references only
                against the VTIMEZONE components contained in the parsed
                calendar.  The calendar must be a single VCALENDAR given as
                ``str`` or ``bytes`` (paths are not accepted) and
                ``multiple`` and ``public_busy`` must be ``False``.  A TZID
                without a local definition is looked up in
                :mod:`zoneinfo`; the global custom timezone cache is neither
                read nor written.  If ``False``, the calendar is imported
                with the usual global timezone resolution rules.
            public_busy: If ``True``, parse only the strict public half-hour
                busy calendar format.  In this mode ``st`` must be ``bytes``
                and ``multiple`` must be false.  No file is read and no
                timezone cache is used.

        Returns:
            Calendar or list of Calendars
        """
        if public_busy:
            if multiple is not False or not isinstance(st, bytes):
                raise ValueError(
                    "Public busy calendars require bytes and multiple=False"
                )
            from icalendar.public_busy import parse_public_busy

            return parse_public_busy(st)

        if not isinstance(isolated_timezones, bool):
            raise ValueError("isolated_timezones must be a boolean.")  # noqa: TRY004
        if isolated_timezones:
            if multiple is not False or public_busy is not False:
                raise ValueError(
                    "Isolated calendars require multiple=False and public_busy=False."
                )
            if not isinstance(st, (str, bytes)):
                raise ValueError(
                    "Isolated calendars accept str or bytes calendar text "
                    "only, not paths."
                )
            return cls._from_ical_isolated(st)

        if isinstance(st, Path):
            st = st.read_bytes()
        elif isinstance(st, str) and "\n" not in st and "\r" not in st:
            path = Path(st)
            try:
                is_file = path.is_file()
            except OSError:
                is_file = False
            if is_file:
                st = path.read_bytes()

        comps = Component.from_ical(st, multiple=True)
        all_timezones_so_far = True
        for comp in comps:
            for component in comp.subcomponents:
                if component.name == "VTIMEZONE":
                    if not all_timezones_so_far:
                        # If a preceding component refers to a VTIMEZONE defined
                        # later in the source st
                        # (forward references are allowed by RFC 5545), then the
                        # earlier component may have
                        # the wrong timezone attached.
                        # However, during computation of comps, all VTIMEZONEs
                        # observed do end up in
                        # the timezone cache. So simply re-running from_ical will
                        # rely on the cache
                        # for those forward references to produce the correct
                        # result.
                        # See test_create_america_new_york_forward_reference.
                        return Component.from_ical(st, multiple)
                else:
                    all_timezones_so_far = False

        # No potentially forward VTIMEZONEs to worry about
        if multiple:
            return comps
        if len(comps) > 1:
            raise ValueError(
                cls._format_error(
                    "Found multiple components where only one is allowed", st
                )
            )
        if len(comps) < 1:
            raise ValueError(
                cls._format_error(
                    "Found no components where exactly one is required", st
                )
            )
        return comps[0]

    @classmethod
    def _from_ical_isolated(cls, st: str | bytes) -> Calendar:
        """Parse a single VCALENDAR with isolated timezone resolution."""
        from icalendar.cal.component import SuspendTimezoneCaching

        with SuspendTimezoneCaching():
            comps = Component.from_ical(st, multiple=True)
        if len(comps) > 1:
            raise ValueError(
                cls._format_error(
                    "Found multiple components where only one is allowed", st
                )
            )
        if len(comps) < 1:
            raise ValueError(
                cls._format_error(
                    "Found no components where exactly one is required", st
                )
            )
        calendar = cast("Calendar", comps[0])
        if calendar.name != "VCALENDAR":
            raise ValueError(cls._format_error("Expected a VCALENDAR component", st))
        definitions = validate_timezone_definitions(calendar)
        timezones = build_timezone_index(definitions)
        apply_timezone_resolution(calendar, timezones)
        calendar._isolated_timezones = True
        calendar._isolated_timezone_definitions = definitions
        return calendar

    def to_ical(self, sorted: bool = True, *, public_busy: bool = False) -> bytes:
        """Serialize the calendar.

        With ``public_busy=False`` (the default), this behaves exactly like
        :meth:`Component.to_ical() <icalendar.cal.component.Component.to_ical>`.

        With ``public_busy=True``, the current object is validated against
        the strict public half-hour busy format and written in canonical
        form.
        """
        if public_busy:
            from icalendar.public_busy import serialize_public_busy

            return serialize_public_busy(self)
        return super().to_ical(sorted=sorted)

    def replace_timezone(self, zone: Timezone, *, approve) -> bool:
        """Replace one of the calendar's own VTIMEZONE definitions.

        This is only available on calendars imported with
        ``Calendar.from_ical(text, isolated_timezones=True)``.  The
        replacement is applied only when the ``approve`` callback accepts it
        and the timezone has not already been replaced since the import.

        Parameters:
            zone: The new VTIMEZONE component.  Its ``TZID`` must match the
                TZID of a VTIMEZONE contained in the calendar; the TZID text
                itself is preserved.
            approve: A callable invoked as
                ``approve(old_bytes, new_bytes)`` where ``old_bytes`` is the
                ``to_ical()`` output of the definition currently in effect
                and ``new_bytes`` is the ``to_ical()`` output of ``zone`` at
                the time this method was called.  It must return ``True`` for
                the replacement to take effect.  If it raises, the exception
                is propagated unchanged and nothing is modified.

        Returns:
            ``True`` when the replacement was applied, ``False`` when the
            callback rejected it or the TZID was already replaced.

        Raises:
            ValueError: If the calendar was not imported in isolated mode,
                ``zone`` is not a :class:`Timezone`, its TZID has no local
                definition, ``approve`` is not callable, or the new
                definition cannot be converted to a timezone.
        """
        if not getattr(self, "_isolated_timezones", False):
            raise ValueError(
                "replace_timezone() requires a calendar imported with "
                "isolated_timezones=True."
            )
        if not isinstance(zone, Timezone):
            raise ValueError(  # noqa: TRY004
                "zone must be a Timezone (VTIMEZONE) component."
            )
        if not callable(approve):
            raise ValueError("approve must be callable.")  # noqa: TRY004
        tzid_values = zone.get("TZID")
        if tzid_values is None:
            raise ValueError("The new Timezone has no TZID property.")
        if isinstance(tzid_values, list):
            if len(tzid_values) != 1 or not str(tzid_values[0]):
                raise ValueError(
                    "The new Timezone must have exactly one non-empty TZID."
                )
            tzid = str(tzid_values[0])
        else:
            tzid = str(tzid_values)
            if not tzid:
                raise ValueError(
                    "The new Timezone must have exactly one non-empty TZID."
                )

        definitions: dict[str, Timezone] = self._isolated_timezone_definitions
        if tzid not in definitions:
            raise ValueError(f"No local VTIMEZONE definition for TZID {tzid!r}.")

        replaced: set[str] = self._replaced_timezones
        if tzid in replaced:
            return False

        old_component = definitions[tzid]
        old_bytes = old_component.to_ical()
        new_bytes = zone.to_ical()

        # Exceptions raised by the callback propagate unchanged and nothing
        # is modified.
        if approve(old_bytes, new_bytes) is not True:
            return False

        # Validate the replacement before touching the calendar: it must be a
        # well-formed, unique definition convertible to a timezone.
        candidate_index = self.subcomponents.index(old_component)
        self.subcomponents[candidate_index] = zone
        try:
            self._validate_replacement(definitions)
        except BaseException:
            self.subcomponents[candidate_index] = old_component
            raise

        definitions[tzid] = zone
        replaced.add(tzid)
        self._rebind_timezone(tzid, zone)
        return True

    def _validate_replacement(
        self,
        definitions: dict[str, Timezone],
    ) -> None:
        """Validate the swapped-in VTIMEZONE or raise for rollback."""
        from icalendar.timezone.isolated import (
            validate_timezone_definitions as _validate,
        )

        current = _validate(self)
        if set(current) != set(definitions):
            raise ValueError("The replacement must keep the set of TZID definitions.")
        build_timezone_index(current)

    def _rebind_timezone(self, tzid: str, zone: Timezone) -> None:
        """Rebind the matching local DATE-TIME values to the new definition.

        Wall-clock values and TZID parameters are preserved; only the
        ``tzinfo`` attached to the datetime objects changes.
        """
        from icalendar.timezone.isolated import _localize

        timezones = build_timezone_index({tzid: zone})
        tzinfo = timezones[tzid]
        for cell, cell_tzid in iter_local_datetime_cells(self):
            if cell_tzid != tzid:
                continue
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

    def to_public_busy(
        self,
        start: datetime,
        end: datetime,
        *,
        uid: str,
        stamp: datetime,
    ) -> Calendar:
        """Project direct ``VFREEBUSY`` busy periods into a public calendar.

        The window ``[start, end)`` uses UTC whole-second datetimes aligned
        to UTC half-hour boundaries.  Only non-``FREE`` ``FREEBUSY`` periods
        in direct ``VFREEBUSY`` components contribute.  Every half-hour cell
        with positive-length overlap is published; adjacent occupied cells
        are merged.

        The source calendar is not modified, and the returned calendar is
        independent of it.

        Example:

        .. code-block:: python

            from datetime import datetime, timezone
            from icalendar import Calendar

            source = Calendar.from_ical(source_ics)
            public = source.to_public_busy(
                datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc),
                datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc),
                uid="public-1",
                stamp=datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc),
            )
            public_bytes = public.to_ical(public_busy=True)
            restored = Calendar.from_ical(public_bytes, public_busy=True)
        """
        from icalendar.public_busy import project_public_busy

        return project_public_busy(
            self,
            start,
            end,
            uid=uid,
            stamp=stamp,
        )

    @property
    def events(self) -> list[Event]:
        """All event components in the calendar.

        This is a shortcut to get all events.
        Modifications do not change the calendar.
        Use :py:meth:`Component.add_component <icalendar.cal.component.Component.add_component>`.

        >>> from icalendar import Calendar
        >>> calendar = Calendar.example()
        >>> event = calendar.events[0]
        >>> event.start
        datetime.date(2022, 1, 1)
        >>> print(event["SUMMARY"])
        New Year's Day
        """
        return self.walk("VEVENT")

    @property
    def todos(self) -> list[Todo]:
        """All todo components in the calendar.

        This is a shortcut to get all todos.
        Modifications do not change the calendar.
        Use :py:meth:`Component.add_component <icalendar.cal.component.Component.add_component>`.
        """
        return self.walk("VTODO")

    @property
    def journals(self) -> list[Journal]:
        """All journal components in the calendar.

        This is a shortcut to get all journals.
        Modifications do not change the calendar.
        Use :py:meth:`Component.add_component <icalendar.cal.component.Component.add_component>`.
        """
        return self.walk("VJOURNAL")

    @property
    def availabilities(self) -> list[Availability]:
        """All :class:`Availability` components in the calendar.

        This is a shortcut to get all availabilities.
        Modifications do not change the calendar.
        Use :py:meth:`Component.add_component <icalendar.cal.component.Component.add_component>`.
        """
        return self.walk("VAVAILABILITY")

    @property
    def freebusy(self) -> list[FreeBusy]:
        """All FreeBusy components in the calendar.

        This is a shortcut to get all FreeBusy.
        Modifications do not change the calendar.
        Use :py:meth:`Component.add_component <icalendar.cal.component.Component.add_component>`.
        """
        return self.walk("VFREEBUSY")

    def get_used_tzids(self) -> set[str]:
        """The set of TZIDs in use.

        This goes through the whole calendar to find all occurrences of
        timezone information like the TZID parameter in all attributes.

        >>> from icalendar import Calendar
        >>> calendar = Calendar.example("timezone_rdate")
        >>> calendar.get_used_tzids()
        {'posix/Europe/Vaduz'}

        Even if you use UTC, this will not show up.
        """
        result = set()
        for _name, value in self.property_items(sorted=False):
            if hasattr(value, "params"):
                result.add(value.params.get("TZID"))
        return result - {None}

    def get_missing_tzids(self) -> set[str]:
        """The set of missing timezone component tzids.

        To create a :rfc:`5545` compatible calendar,
        all of these timezones should be added.

        UTC is excluded: per :rfc:`5545#section-3.2.19`, UTC datetimes use
        the ``Z`` suffix and never require a VTIMEZONE component.
        """
        tzids = self.get_used_tzids() - {"UTC"}
        for timezone in self.timezones:
            # discard (not remove) — a VTIMEZONE may exist for a timezone not
            # referenced by any event TZID (e.g. added by x-wr-timezone conversion)
            tzids.discard(timezone.tz_name)
        return tzids

    @property
    def timezones(self) -> list[Timezone]:
        """Return the timezones components in this calendar.

        >>> from icalendar import Calendar
        >>> calendar = Calendar.example("pacific_fiji")
        >>> [timezone.tz_name for timezone in calendar.timezones]
        ['custom_Pacific/Fiji']

        .. note::

            This is a read-only property.
        """
        return self.walk("VTIMEZONE")

    def add_missing_timezones(
        self,
        first_date: date = Timezone.DEFAULT_FIRST_DATE,
        last_date: date = Timezone.DEFAULT_LAST_DATE,
    ):
        """Add all missing VTIMEZONE components.

        This adds all the timezone components that are required.
        VTIMEZONE components are inserted at the beginning of the calendar
        to ensure they appear before other components that reference them.

        .. note::

            Timezones that are not known will not be added.

        :param first_date: earlier than anything that happens in the calendar
        :param last_date: later than anything happening in the calendar

        >>> from icalendar import Calendar, Event
        >>> from datetime import datetime
        >>> from zoneinfo import ZoneInfo
        >>> calendar = Calendar()
        >>> event = Event()
        >>> calendar.add_component(event)
        >>> event.start = datetime(1990, 10, 11, 12, tzinfo=ZoneInfo("Europe/Berlin"))
        >>> calendar.timezones
        []
        >>> calendar.add_missing_timezones()
        >>> calendar.timezones[0].tz_name
        'Europe/Berlin'
        >>> calendar.get_missing_tzids()  # check that all are added
        set()
        """
        missing_tzids = self.get_missing_tzids()
        if not missing_tzids:
            return

        existing_timezone_count = len(self.timezones)

        for tzid in missing_tzids:
            try:
                timezone = Timezone.from_tzid(
                    tzid, first_date=first_date, last_date=last_date
                )
            except ValueError:
                continue
            self.subcomponents.insert(existing_timezone_count, timezone)
            existing_timezone_count += 1

    calendar_name = multi_language_text_property(
        "NAME",
        "X-WR-CALNAME",
        """This property specifies the name of the calendar.

    This implements :rfc:`7986` ``NAME`` and ``X-WR-CALNAME``.

    Property Parameters:
        IANA, non-standard, alternate text
        representation, and language property parameters can be specified
        on this property.

    Conformance:
        This property can be specified multiple times in an
        iCalendar object.  However, each property MUST represent the name
        of the calendar in a different language.

    Description:
        This property is used to specify a name of the
        iCalendar object that can be used by calendar user agents when
        presenting the calendar data to a user.  Whilst a calendar only
        has a single name, multiple language variants can be specified by
        including this property multiple times with different "LANGUAGE"
        parameter values on each.

    Example:
        Below, we set the name of the calendar.

        .. code-block:: pycon

            >>> from icalendar import Calendar
            >>> calendar = Calendar()
            >>> calendar.calendar_name = "My Calendar"
            >>> print(calendar.to_ical())
            BEGIN:VCALENDAR
            NAME:My Calendar
            X-WR-CALNAME:My Calendar
            END:VCALENDAR
    """,
    )

    description = multi_language_text_property(
        "DESCRIPTION",
        "X-WR-CALDESC",
        """This property specifies the description of the calendar.

    This implements :rfc:`7986` ``DESCRIPTION`` and ``X-WR-CALDESC``.

    Conformance:
        This property can be specified multiple times in an
        iCalendar object.  However, each property MUST represent the
        description of the calendar in a different language.

    Description:
        This property is used to specify a lengthy textual
        description of the iCalendar object that can be used by calendar
        user agents when describing the nature of the calendar data to a
        user.  Whilst a calendar only has a single description, multiple
        language variants can be specified by including this property
        multiple times with different "LANGUAGE" parameter values on each.

    Example:
        Below, we add a description to a calendar.

        .. code-block:: pycon

            >>> from icalendar import Calendar
            >>> calendar = Calendar()
            >>> calendar.description = "This is a calendar"
            >>> print(calendar.to_ical())
            BEGIN:VCALENDAR
            DESCRIPTION:This is a calendar
            X-WR-CALDESC:This is a calendar
            END:VCALENDAR
    """,
    )

    color = single_string_property(
        "COLOR",
        """This property specifies a color used for displaying the calendar.

    This implements :rfc:`7986` ``COLOR`` and ``X-APPLE-CALENDAR-COLOR``.
    Please note that since :rfc:`7986`, subcomponents can have their own color.

    Property Parameters:
        IANA and non-standard property parameters can
        be specified on this property.

    Conformance:
        This property can be specified once in an iCalendar
        object or in ``VEVENT``, ``VTODO``, or ``VJOURNAL`` calendar components.

    Description:
        This property specifies a color that clients MAY use
        when presenting the relevant data to a user.  Typically, this
        would appear as the "background" color of events or tasks.  The
        value is a case-insensitive color name taken from the CSS3 set of
        names, defined in Section 4.3 of `W3C.REC-css3-color-20110607 <https://www.w3.org/TR/css-color-3/>`_.

    Example:
        ``"turquoise"``, ``"#ffffff"``

        .. code-block:: pycon

            >>> from icalendar import Calendar
            >>> calendar = Calendar()
            >>> calendar.color = "black"
            >>> print(calendar.to_ical())
            BEGIN:VCALENDAR
            COLOR:black
            END:VCALENDAR

    """,
        "X-APPLE-CALENDAR-COLOR",
    )
    categories = categories_property
    uid = uid_property
    prodid = single_string_property(
        "PRODID",
        """PRODID specifies the identifier for the product that created the iCalendar object.

Conformance:
    The property MUST be specified once in an iCalendar object.

Description:
    The vendor of the implementation SHOULD assure that
    this is a globally unique identifier; using some technique such as
    an FPI value, as defined in [ISO.9070.1991].

    This property SHOULD NOT be used to alter the interpretation of an
    iCalendar object beyond the semantics specified in this memo.  For
    example, it is not to be used to further the understanding of non-
    standard properties.

Example:
    The following is an example of this property. It does not
    imply that English is the default language.

    .. code-block:: text

        -//ABC Corporation//NONSGML My Product//EN
""",
    )
    version = single_string_property(
        "VERSION",
        """VERSION of the calendar specification.

The default is ``"2.0"`` for :rfc:`5545`.

Purpose:
    This property specifies the identifier corresponding to the
    highest version number or the minimum and maximum range of the
    iCalendar specification that is required in order to interpret the
    iCalendar object.


      """,
    )

    calscale = single_string_property(
        "CALSCALE",
        """CALSCALE defines the calendar scale used for the calendar information specified in the iCalendar object.

Compatibility:
    :rfc:`7529` makes the case that GREGORIAN stays the default and other calendar scales
    are implemented on the RRULE.

Conformance:
    This property can be specified once in an iCalendar
    object.  The default value is "GREGORIAN".

Description:
    This memo is based on the Gregorian calendar scale.
    The Gregorian calendar scale is assumed if this property is not
    specified in the iCalendar object.  It is expected that other
    calendar scales will be defined in other specifications or by
    future versions of this memo.
        """,
        default="GREGORIAN",
    )
    method = single_string_property(
        "METHOD",
        """METHOD defines the iCalendar object method associated with the calendar object.

Description:
    When used in a MIME message entity, the value of this
    property MUST be the same as the Content-Type "method" parameter
    value.  If either the "METHOD" property or the Content-Type
    "method" parameter is specified, then the other MUST also be
    specified.

    No methods are defined by this specification.  This is the subject
    of other specifications, such as the iCalendar Transport-
    independent Interoperability Protocol (iTIP) defined by :rfc:`5546`.

    If this property is not present in the iCalendar object, then a
    scheduling transaction MUST NOT be assumed.  In such cases, the
    iCalendar object is merely being used to transport a snapshot of
    some calendar information; without the intention of conveying a
    scheduling semantic.
""",
    )
    url = url_property
    source = source_property

    @property
    def refresh_interval(self) -> timedelta | None:
        """REFRESH-INTERVAL specifies a suggested minimum interval for
        polling for changes of the calendar data from the original source
        of that data.

        Conformance:
            This property can be specified once in an iCalendar
            object, consisting of a positive duration of time.

        Description:
            This property specifies a positive duration that gives
            a suggested minimum polling interval for checking for updates to
            the calendar data.  The value of this property SHOULD be used by
            calendar user agents to limit the polling interval for calendar
            data updates to the minimum interval specified.

        Raises:
            ValueError: When setting a negative duration.
        """
        refresh_interval = self.get("REFRESH-INTERVAL")
        return refresh_interval.dt if refresh_interval else None

    @refresh_interval.setter
    def refresh_interval(self, value: timedelta | None):
        """Set the REFRESH-INTERVAL."""
        if not isinstance(value, timedelta) and value is not None:
            raise TypeError(
                "REFRESH-INTERVAL must be either a positive timedelta,"
                " or None to delete it."
            )
        if value is not None and value.total_seconds() <= 0:
            raise ValueError("REFRESH-INTERVAL must be a positive timedelta.")
        if value is not None:
            del self.refresh_interval
            self.add("REFRESH-INTERVAL", value)
        else:
            del self.refresh_interval

    @refresh_interval.deleter
    def refresh_interval(self):
        """Delete REFRESH-INTERVAL."""
        self.pop("REFRESH-INTERVAL")

    images = images_property

    @classmethod
    def new(
        cls,
        /,
        calscale: str | None = None,
        categories: Sequence[str] = (),
        color: str | None = None,
        concepts: CONCEPTS_TYPE_SETTER = None,
        description: str | None = None,
        language: str | None = None,
        last_modified: date | datetime | None = None,
        links: LINKS_TYPE_SETTER = None,
        method: str | None = None,
        name: str | None = None,
        organization: str | None = None,
        prodid: str | None = None,
        refresh_interval: timedelta | None = None,
        refids: list[str] | str | None = None,
        related_to: RELATED_TO_TYPE_SETTER = None,
        source: str | None = None,
        subcomponents: Iterable[Component] | None = None,
        uid: str | uuid.UUID | None = None,
        url: str | None = None,
        version: str = "2.0",
    ):
        """Create a new Calendar with all required properties.

        This creates a new Calendar in accordance with :rfc:`5545` and :rfc:`7986`.

        Parameters:
            calscale: The :attr:`calscale` of the calendar.
            categories: The :attr:`categories` of the calendar.
            color: The :attr:`color` of the calendar.
            concepts: The :attr:`~icalendar.Component.concepts` of the calendar.
            description: The :attr:`description` of the calendar.
            language: The language for the calendar. Used to generate localized `prodid`.
            last_modified: The :attr:`~icalendar.Component.last_modified` of the calendar.
            links: The :attr:`~icalendar.Component.links` of the calendar.
            method: The :attr:`method` of the calendar.
            name: The :attr:`calendar_name` of the calendar.
            organization: The organization name. Used to generate `prodid` if not provided.
            prodid: The :attr:`prodid` of the component. If None and organization is provided,
                generates a `prodid` in format "-//organization//name//language".
            refresh_interval: The :attr:`refresh_interval` of the calendar.
            refids: :attr:`~icalendar.Component.refids` of the calendar.
            related_to: :attr:`~icalendar.Component.related_to` of the calendar.
            source: The :attr:`source` of the calendar.
            subcomponents: The subcomponents of the calendar.
            uid: The :attr:`uid` of the calendar.
                If None, this is set to a new :func:`uuid.uuid4`.
            url: The :attr:`url` of the calendar.
            version: The :attr:`version` of the calendar.

        Returns:
            :class:`Calendar`

        Raises:
            ~error.InvalidCalendar: If the content is not valid according to :rfc:`5545`.

        .. warning:: As time progresses, we will be stricter with the validation.
        """
        calendar: Calendar = super().new(
            last_modified=last_modified,
            links=links,
            related_to=related_to,
            refids=refids,
            concepts=concepts,
        )

        # Generate prodid if not provided but organization is given
        if prodid is None and organization:
            app_name = name or "Calendar"
            lang = language.upper() if language else "EN"
            prodid = f"-//{organization}//{app_name}//{lang}"
        elif prodid is None:
            prodid = f"-//collective//icalendar//{__version__}//EN"

        calendar.prodid = prodid
        calendar.version = version
        calendar.calendar_name = name
        calendar.color = color
        calendar.description = description
        calendar.method = method
        calendar.calscale = calscale
        calendar.categories = categories
        calendar.uid = uid if uid is not None else uuid.uuid4()
        calendar.url = url
        calendar.refresh_interval = refresh_interval
        calendar.source = source
        if subcomponents is not None:
            calendar.subcomponents = list(subcomponents)

        return calendar

    def validate(self):
        """Validate that the calendar has required properties and components.

        This method can be called explicitly to validate a calendar before output.

        Raises:
            ~error.IncompleteComponent: If the calendar lacks required properties or
                components.
        """
        if not self.get("PRODID"):
            raise IncompleteComponent("Calendar must have a PRODID")
        if not self.get("VERSION"):
            raise IncompleteComponent("Calendar must have a VERSION")
        if not self.subcomponents:
            raise IncompleteComponent(
                "Calendar must contain at least one component (event, todo, etc.)"
            )


__all__ = ["Calendar"]
