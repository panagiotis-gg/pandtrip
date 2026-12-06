from datetime import date, time

import pytest

from apps.places import hours

MONDAY = date(2027, 5, 3)
SATURDAY = date(2027, 5, 8)
SUNDAY = date(2027, 5, 9)
WEEKLY = "Mo-Fr 09:00-17:00; Sa 10:00-14:00; Su off"


@pytest.mark.parametrize(
    ("text", "day", "start", "end", "expected"),
    [
        (WEEKLY, MONDAY, time(10), time(12), hours.OPEN),
        (WEEKLY, SUNDAY, time(10), time(12), hours.CLOSED),
        (WEEKLY, SATURDAY, time(13), time(15), hours.CLOSES_EARLY),
        (WEEKLY, MONDAY, time(8), time(9, 30), hours.CLOSED),
        ("Mo-Su 08:00-23:00", SUNDAY, time(22, 30), time(23, 30), hours.CLOSES_EARLY),
        ("24/7", SUNDAY, time(3), time(4), hours.OPEN),
        ("Mo-Su 18:00-02:00", SATURDAY, time(1), time(1, 30), hours.OPEN),
        ("Mo-Su 18:00-02:00", SATURDAY, time(23), time(1, 30), hours.OPEN),
        ("Tu-Su 10:00-18:00; Mo off; PH off", MONDAY, time(11), time(12), hours.CLOSED),
        ("Mo-Fr 09:00-13:00,17:00-21:00", MONDAY, time(14), time(15), hours.CLOSED),
        ("Mo-Fr 09:00-13:00,17:00-21:00", MONDAY, time(17), time(18), hours.OPEN),
        ("Sa,PH 10:00-14:00", SATURDAY, time(10), time(11), hours.OPEN),
        ("Sa 10:00-14:00", MONDAY, time(10), time(11), hours.CLOSED),
        ("Fr-Mo 10:00-12:00", SUNDAY, time(10), time(11), hours.OPEN),
        ("Mo-Su 09:00-18:00; Su 10:00-14:00", SUNDAY, time(15), time(16), hours.CLOSED),
        ("mo-fr 09:00-17:00", MONDAY, time(10), time(11), hours.OPEN),
    ],
)  # fmt: skip
def test_visits_are_checked_against_weekly_hours(text, day, start, end, expected):
    assert hours.check(text, day, start, end) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Jan-Mar 10:00-16:00",
        "Mo-Fr",
        "sunrise-sunset",
        "Mo-Fr 10:00+",
        "2027 Dec 25 off",
        "Mo[1] 10:00-12:00",
        "by appointment",
        "Mo-Fr 25:99-26:00",
        '"call us"',
    ],
)
def test_hours_that_cannot_be_read_safely_give_no_answer(text):
    assert hours.check(text, MONDAY, time(10), time(11)) == hours.UNKNOWN


def test_closing_time_is_given_for_a_visit_that_runs_late():
    assert hours.closing_time(WEEKLY, SATURDAY, time(13)) == "14:00"
    assert hours.closing_time("Mo-Su 18:00-02:00", SATURDAY, time(23)) == "02:00"
    assert hours.closing_time(WEEKLY, SUNDAY, time(13)) is None
