"""Tests for strict public half-hour busy calendars."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from icalendar import Calendar, FreeBusy
from icalendar.prop import vPeriod

UTC = timezone.utc
WINDOW_START = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
WINDOW_END = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
STAMP = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
UID = "public-uid_1.2-3"


def lines_to_bytes(lines: list[str]) -> bytes:
    return ("\r\n".join(lines) + "\r\n").encode()


SOURCE_ICS = lines_to_bytes(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//test//source//EN",
        "BEGIN:VEVENT",
        "UID:event-1",
        "DTSTAMP:20240101T000000Z",
        "DTSTART:20240101T080000Z",
        "DTEND:20240101T083000Z",
        "SUMMARY:must not be projected",
        "END:VEVENT",
        "BEGIN:VFREEBUSY",
        "UID:fb-1",
        "DTSTAMP:20240101T000000Z",
        "FREEBUSY;FBTYPE=BUSY:20240101T090000Z/20240101T093000Z",
        "FREEBUSY;FBTYPE=BUSY-TENTATIVE:20240101T093000Z/20240101T100000Z",
        "FREEBUSY;FBTYPE=BUSY-UNAVAILABLE:20240101T100000Z/20240101T101500Z",
        "FREEBUSY;FBTYPE=FREE:20240101T103000Z/20240101T110000Z",
        "FREEBUSY:20231231T000000Z/20231231T233000Z",
        "FREEBUSY:20240102T000000Z/20240102T010000Z",
        "END:VFREEBUSY",
        "BEGIN:VFREEBUSY",
        "UID:fb-2",
        "DTSTAMP:20240101T000000Z",
        "FREEBUSY;FBTYPE=BUSY:20240101T120000Z/20240101T123000Z",
        "END:VFREEBUSY",
        "END:VCALENDAR",
    ]
)

EXPECTED_PUBLIC_ICS = lines_to_bytes(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:public-busy",
        "BEGIN:VFREEBUSY",
        f"UID:{UID}",
        "DTSTAMP:20240101T120000Z",
        "DTSTART:20240101T000000Z",
        "DTEND:20240102T000000Z",
        "FREEBUSY:20240101T090000Z/20240101T103000Z",
        "FREEBUSY:20240101T120000Z/20240101T123000Z",
        "END:VFREEBUSY",
        "END:VCALENDAR",
    ]
)

COMMA_AND_FOLDED_ICS = lines_to_bytes(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:public-busy",
        "BEGIN:VFREEBUSY",
        "UID:comma-folded",
        "DTSTAMP:20240101T120000Z",
        "DTSTART:20240101T000000Z",
        "DTEND:20240102T000000Z",
        "FREEBUSY:20240101T090000Z/20240101T093000Z,20240101T100000Z/20240101T103000Z",
        "FREEBUSY:20240101T120000Z/20240101T12",
        " 3000Z",
        "END:VFREEBUSY",
        "END:VCALENDAR",
    ]
)

EXPECTED_COMMA_PUBLIC_ICS = lines_to_bytes(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:public-busy",
        "BEGIN:VFREEBUSY",
        "UID:comma-folded",
        "DTSTAMP:20240101T120000Z",
        "DTSTART:20240101T000000Z",
        "DTEND:20240102T000000Z",
        "FREEBUSY:20240101T090000Z/20240101T093000Z",
        "FREEBUSY:20240101T100000Z/20240101T103000Z",
        "FREEBUSY:20240101T120000Z/20240101T123000Z",
        "END:VFREEBUSY",
        "END:VCALENDAR",
    ]
)

ONE_SEGMENT_PUBLIC_ICS = lines_to_bytes(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:public-busy",
        "BEGIN:VFREEBUSY",
        "UID:one",
        "DTSTAMP:20240101T120000Z",
        "DTSTART:20240101T000000Z",
        "DTEND:20240102T000000Z",
        "FREEBUSY:20240101T090000Z/20240101T093000Z",
        "END:VFREEBUSY",
        "END:VCALENDAR",
    ]
)


def test_projection_uses_only_direct_freebusy_and_merges_cells() -> None:
    source = Calendar.from_ical(SOURCE_ICS)
    source_bytes_before = source.to_ical()

    public = source.to_public_busy(
        WINDOW_START,
        WINDOW_END,
        uid=UID,
        stamp=STAMP,
    )

    assert public.to_ical(public_busy=True) == EXPECTED_PUBLIC_ICS
    # Projection does not mutate the source calendar.
    assert source.to_ical() == source_bytes_before
    # The result is a separate object graph.
    assert public.freebusy[0] is not source.freebusy[0]
    public.freebusy[0].uid = "changed-public-uid"
    assert source.freebusy[0].uid == "fb-1"


def test_public_roundtrip_accepts_folding_and_comma_lists() -> None:
    restored = Calendar.from_ical(COMMA_AND_FOLDED_ICS, public_busy=True)
    assert restored.to_ical(public_busy=True) == EXPECTED_COMMA_PUBLIC_ICS

    canonical = Calendar.from_ical(EXPECTED_PUBLIC_ICS, public_busy=True)
    assert canonical.to_ical(public_busy=True) == EXPECTED_PUBLIC_ICS
    assert canonical.to_ical(public_busy=True) == (
        Calendar.from_ical(EXPECTED_PUBLIC_ICS, public_busy=True).to_ical(
            public_busy=True
        )
    )


@pytest.mark.parametrize(
    ("start", "end", "uid", "stamp"),
    [
        (datetime(2024, 1, 1, 0, 1, tzinfo=UTC), WINDOW_END, UID, STAMP),
        (WINDOW_START, datetime(2024, 1, 2, 0, 1, tzinfo=UTC), UID, STAMP),
        (WINDOW_END, WINDOW_START, UID, STAMP),
        (datetime(2024, 1, 1), WINDOW_END, UID, STAMP),
        (WINDOW_START, datetime(2024, 1, 2), UID, STAMP),
        (WINDOW_START, WINDOW_END, "bad uid!", STAMP),
        (WINDOW_START, WINDOW_END, "x" * 65, STAMP),
        (WINDOW_START, WINDOW_END, UID, datetime(2024, 1, 1, 12, 0, 0, 1, UTC)),
        (WINDOW_START, WINDOW_END, UID, datetime(2024, 1, 1, 12)),
        (
            datetime(2024, 1, 1, 1, 0, tzinfo=timezone(timedelta(hours=1))),
            datetime(2024, 1, 2, 1, 0, tzinfo=timezone(timedelta(hours=1))),
            UID,
            STAMP,
        ),
        (
            WINDOW_START,
            WINDOW_END,
            UID,
            datetime(2024, 1, 1, 12, tzinfo=timezone(timedelta(hours=1))),
        ),
    ],
)
def test_invalid_projection_arguments(
    start: datetime, end: datetime, uid: str, stamp: datetime
) -> None:
    with pytest.raises(ValueError):
        Calendar().to_public_busy(start, end, uid=uid, stamp=stamp)


def test_value_errors_do_not_echo_input() -> None:
    with pytest.raises(ValueError) as exc_info:
        Calendar().to_public_busy(
            WINDOW_START,
            WINDOW_END,
            uid="SECRET-UID!",
            stamp=STAMP,
        )
    assert "SECRET-UID" not in str(exc_info.value)


@pytest.mark.parametrize(
    "freebusy_line",
    [
        "FREEBUSY;FBTYPE=NOT-A-TYPE:20240101T090000Z/20240101T093000Z",
        "FREEBUSY:20240101T090000/20240101T093000",
    ],
)
def test_invalid_source_freebusy_is_rejected(freebusy_line: str) -> None:
    source_ics = lines_to_bytes(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:source",
            "BEGIN:VFREEBUSY",
            "UID:source",
            "DTSTAMP:20240101T000000Z",
            freebusy_line,
            "END:VFREEBUSY",
            "END:VCALENDAR",
        ]
    )
    source = Calendar.from_ical(source_ics)
    with pytest.raises(ValueError):
        source.to_public_busy(WINDOW_START, WINDOW_END, uid=UID, stamp=STAMP)


@pytest.mark.parametrize(
    "freebusy_line",
    [
        "FREEBUSY:20240101T093000Z/20240101T090000Z",
        "FREEBUSY:20240101T090000Z/20240101T093000.5Z",
    ],
)
def test_invalid_source_bytes_are_rejected_by_ordinary_parser(
    freebusy_line: str,
) -> None:
    source_ics = lines_to_bytes(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:source",
            "BEGIN:VFREEBUSY",
            "UID:source",
            "DTSTAMP:20240101T000000Z",
            freebusy_line,
            "END:VFREEBUSY",
            "END:VCALENDAR",
        ]
    )
    with pytest.raises(ValueError):
        Calendar.from_ical(source_ics)


def test_public_parser_requires_bytes_and_single_mode() -> None:
    with pytest.raises(ValueError):
        Calendar.from_ical(EXPECTED_PUBLIC_ICS.decode(), public_busy=True)
    with pytest.raises(ValueError):
        Calendar.from_ical(EXPECTED_PUBLIC_ICS, multiple=True, public_busy=True)
    with pytest.raises(ValueError):
        Calendar.from_ical("/does/not/exist/public.ics", public_busy=True)
    with pytest.raises(ValueError):
        Calendar.from_ical(b"", public_busy=True)


INVALID_PUBLIC_CALENDARS = [
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:public-busy\r\n",
    EXPECTED_PUBLIC_ICS.replace(b"END:VFREEBUSY", b"END:VCALENDAR", 1),
    EXPECTED_PUBLIC_ICS.replace(
        b"END:VFREEBUSY",
        b"BEGIN:VEVENT\r\nEND:VEVENT\r\nEND:VFREEBUSY",
        1,
    ),
    EXPECTED_PUBLIC_ICS.replace(b"FREEBUSY:", b"FREEBUSY;X=Y:", 1),
    EXPECTED_PUBLIC_ICS.replace(
        b"FREEBUSY:20240101T090000Z/20240101T103000Z",
        b"FREEBUSY:20240101T090000Z/PT90M",
        1,
    ),
    EXPECTED_PUBLIC_ICS.replace(b"PRODID:public-busy", b"PRODID:other", 1),
    EXPECTED_PUBLIC_ICS.replace(b"UID:public-uid_1.2-3", b"UID:bad!", 1),
    ONE_SEGMENT_PUBLIC_ICS.replace(
        b"DTEND:20240102T000000Z", b"DTEND:20240101T090000Z"
    ),
    COMMA_AND_FOLDED_ICS.replace(
        b"20240101T100000Z/20240101T103000Z",
        b"20240101T093000Z/20240101T100000Z",
        1,
    ),
]


@pytest.mark.parametrize("data", INVALID_PUBLIC_CALENDARS)
def test_invalid_public_calendar_bytes_are_rejected(data: bytes) -> None:
    with pytest.raises(ValueError):
        Calendar.from_ical(data, public_busy=True)


def test_public_writer_validates_current_object_after_mutation() -> None:
    calendar = Calendar.from_ical(ONE_SEGMENT_PUBLIC_ICS, public_busy=True)
    freebusy = calendar.freebusy[0]

    adjacent = vPeriod(
        (
            datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            datetime(2024, 1, 1, 10, 0, tzinfo=UTC),
        )
    )
    adjacent.params.clear()
    freebusy.add("FREEBUSY", adjacent, encode=0)
    with pytest.raises(ValueError):
        calendar.to_ical(public_busy=True)

    parameterized = Calendar.from_ical(EXPECTED_COMMA_PUBLIC_ICS, public_busy=True)
    parameterized.freebusy[0]["FREEBUSY"][0].params["FBTYPE"] = "FREE"
    with pytest.raises(ValueError):
        parameterized.to_ical(public_busy=True)

    extra_property = Calendar.from_ical(ONE_SEGMENT_PUBLIC_ICS, public_busy=True)
    extra_property.freebusy[0].add("COMMENT", "not allowed")
    with pytest.raises(ValueError):
        extra_property.to_ical(public_busy=True)

    extra_component = Calendar.from_ical(ONE_SEGMENT_PUBLIC_ICS, public_busy=True)
    extra_component.add_component(FreeBusy())
    with pytest.raises(ValueError):
        extra_component.to_ical(public_busy=True)

    changed_prodid = Calendar.from_ical(ONE_SEGMENT_PUBLIC_ICS, public_busy=True)
    changed_prodid.prodid = "changed"
    with pytest.raises(ValueError):
        changed_prodid.to_ical(public_busy=True)


def test_public_and_normal_parsing_are_concurrent_and_stable() -> None:
    normal_data = lines_to_bytes(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:source",
            "BEGIN:VFREEBUSY",
            "UID:normal",
            "DTSTAMP:20240101T000000Z",
            "FREEBUSY:20240101T090000Z/20240101T093000Z",
            "END:VFREEBUSY",
            "END:VCALENDAR",
        ]
    )
    expected_public = Calendar.from_ical(EXPECTED_PUBLIC_ICS, public_busy=True).to_ical(
        public_busy=True
    )
    expected_normal = Calendar.from_ical(normal_data).to_ical()

    def parse_public() -> bytes:
        return Calendar.from_ical(EXPECTED_PUBLIC_ICS, public_busy=True).to_ical(
            public_busy=True
        )

    def parse_normal() -> bytes:
        return Calendar.from_ical(normal_data).to_ical()

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(parse_public if index % 2 == 0 else parse_normal)
            for index in range(80)
        ]
        results = [future.result() for future in futures]

    assert results[0::2] == [expected_public] * 40
    assert results[1::2] == [expected_normal] * 40


def test_default_and_explicit_false_keep_ordinary_serialization() -> None:
    source = Calendar.from_ical(SOURCE_ICS)
    assert source.to_ical(public_busy=False) == source.to_ical()
    assert Calendar.from_ical(SOURCE_ICS).freebusy[0].uid == "fb-1"
