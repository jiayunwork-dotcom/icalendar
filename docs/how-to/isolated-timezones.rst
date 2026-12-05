.. _isolated_timezones:

====================================
Isolated timezones and corrections
====================================

When you receive a calendar update that changes a ``VTIMEZONE`` definition,
you may want to keep using exactly the definition you (or the person on
duty) approved instead of whatever the global timezone cache happens to
hold.  ``Calendar.from_ical(text, isolated_timezones=True)`` imports a
calendar whose TZID references are resolved only with the calendar's own
``VTIMEZONE`` components.

Rules of an isolated import
----------------------------

* the input is the calendar text as ``str`` or ``bytes`` (a string is
  never treated as a file path), a single ``VCALENDAR``, with
  ``multiple=False`` and ``public_busy=False``;
* only ``VTIMEZONE`` components that are direct children of the
  ``VCALENDAR`` are considered and TZIDs are matched verbatim;
* a definition may appear after the properties that reference it;
* every definition must have exactly one non-empty ``TZID`` and the same
  TZID must not be defined twice;
* only the ``DTSTART``, ``DTEND``, ``RECURRENCE-ID``, ``RDATE`` and
  ``EXDATE`` properties of direct ``VEVENT`` components are rebound,
  including list items and both endpoints of PERIOD values;
* a TZID without a local definition is looked up in :mod:`zoneinfo`;
* the global custom timezone cache is neither read nor written.

Importing in isolated mode
--------------------------

.. code-block:: python

    from icalendar import Calendar

    with open("duty.ics", "rb") as f:
        text = f.read()

    calendar = Calendar.from_ical(text, isolated_timezones=True)

    event = calendar.events[0]
    print(event["DTSTART"].dt)  # bound to the VTIMEZONE inside duty.ics

The usual, non-isolated behavior is unchanged when the flag is omitted or
set to ``False``.

Approving a corrected VTIMEZONE
-------------------------------

Suppose a corrected calendar arrives with a new ``VTIMEZONE`` for the same
TZID.  Parse the new definition and present both versions to the operator:

.. code-block:: python

    from icalendar import Calendar, Timezone

    calendar = Calendar.from_ical(old_text, isolated_timezones=True)
    new_zone = Timezone.from_ical(new_vtimezone_bytes)

    def approve(old_bytes: bytes, new_bytes: bytes) -> bool:
        # Show both to_ical() versions to the person on duty and return
        # whether the correction is accepted.
        return operator_accepts(old_bytes, new_bytes)

    if calendar.replace_timezone(new_zone, approve=approve):
        # The VTIMEZONE was swapped and every matching local DATE-TIME was
        # rebound; wall-clock values and TZID parameters are preserved.
        data = calendar.to_ical()
    else:
        # Rejected, or this TZID was already corrected: the calendar keeps
        # the version that is currently in effect.
        data = calendar.to_ical()

The callback receives the ``to_ical()`` bytes of the definition currently
in effect and those of the proposed zone at the moment
``replace_timezone`` was called.  Exceptions raised by the callback are
propagated unchanged and nothing is modified.  A TZID can only be replaced
once per imported calendar; later attempts return ``False``.

Exporting and re-reading
------------------------

Every export contains exactly one complete, effective version of the
calendar.  Re-importing the export in isolated mode reads back the
approved times:

.. code-block:: python

    exported = calendar.to_ical()
    reread = Calendar.from_ical(exported, isolated_timezones=True)
    assert reread.events[0]["DTSTART"].dt == calendar.events[0]["DTSTART"].dt

Corrections of different TZIDs are independent: while an approval callback
for one name is waiting, other names can still be corrected and the
calendar can still be exported.  When two names occur in the same event,
both successful corrections are retained.
