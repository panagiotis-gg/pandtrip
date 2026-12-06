from datetime import date

import pytest
from django.db import IntegrityError, transaction

from apps.changelog.models import ChangeLog
from apps.trips import selectors, services
from apps.trips.models import City, TripCity, TripMember

pytestmark = pytest.mark.django_db


def test_creating_a_trip_makes_the_creator_its_owner(user, trip):
    membership = selectors.membership_of(user, trip)

    assert membership.role == TripMember.Role.OWNER
    assert [stop.city.name_en for stop in selectors.stops_of(trip)] == ["Lisbon"]


def test_creating_a_trip_is_recorded_in_the_change_history(user, trip):
    entries = ChangeLog.objects.filter(trip_id=trip.pk).order_by("id")

    assert [(e.entity_type, e.action) for e in entries] == [
        ("trips.trip", "create"),
        ("trips.tripcity", "create"),
    ]
    assert entries[0].after == {"name": "Lisbon weekend"}
    assert all(e.actor == user for e in entries)


def test_trip_dates_come_from_its_cities(user, trip):
    services.add_stop(
        user,
        trip,
        city_name="Porto",
        country="Portugal",
        starts_on=date(2027, 5, 4),
        ends_on=date(2027, 5, 7),
        language="en",
    )
    loaded = selectors.trip_for(user, trip.pk)

    assert (loaded.starts_on, loaded.ends_on) == (date(2027, 5, 1), date(2027, 5, 7))


def test_a_city_must_not_end_before_it_starts(user):
    with pytest.raises(services.TripError):
        services.create_trip(
            user,
            name="Backwards",
            city_name="Rome",
            country="",
            starts_on=date(2027, 5, 4),
            ends_on=date(2027, 5, 1),
            language="en",
        )


def test_the_database_also_refuses_a_city_that_ends_before_it_starts(trip):
    stop = trip.stops.get()
    stop.ends_on = date(2027, 4, 1)

    with pytest.raises(IntegrityError), transaction.atomic():
        stop.save()


def test_a_known_city_is_reused_whatever_language_or_case_it_was_typed_in(make_trip):
    greek = City.objects.create(name_el="Αθήνα", name_en="Athens", country="Greece")

    trip = make_trip(city_name="ATHENS", country="greece")

    assert trip.stops.get().city == greek


def test_a_new_city_is_stored_in_the_language_it_was_typed_in(make_trip):
    trip = make_trip(city_name="Θεσσαλονίκη", country="Ελλάδα", language="el")
    city = trip.stops.get().city

    assert (city.name_el, city.name_en) == ("Θεσσαλονίκη", "")


def test_a_city_name_falls_back_to_the_other_language(settings):
    from django.utils import translation

    city = City(name_el="Ναύπλιο", name_en="")
    with translation.override("en"):
        assert city.display_name == "Ναύπλιο"


def test_renaming_bumps_the_version_and_records_before_and_after(user, trip):
    renamed = services.rename_trip(user, trip, version=1, name="Lisbon long weekend")

    assert renamed.version == 2
    entry = ChangeLog.objects.filter(action="update").get()
    assert (entry.before, entry.after) == (
        {"name": "Lisbon weekend"},
        {"name": "Lisbon long weekend"},
    )


def test_an_edit_started_from_an_old_version_is_refused(user, trip):
    services.rename_trip(user, trip, version=1, name="First change")

    with pytest.raises(services.StaleEdit):
        services.rename_trip(user, trip, version=1, name="Second change from a stale page")

    trip.refresh_from_db()
    assert trip.name == "First change"


def test_an_editor_can_change_the_trip(other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)

    services.rename_trip(other_user, trip, version=1, name="Edited by a companion")


def test_a_viewer_cannot_change_the_trip(other_user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    with pytest.raises(services.TripError):
        services.rename_trip(other_user, trip, version=1, name="Not allowed")


def test_someone_outside_the_trip_cannot_change_it(other_user, trip):
    with pytest.raises(services.TripError):
        services.rename_trip(other_user, trip, version=1, name="Not allowed")


def test_only_the_owner_can_delete_a_trip(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)

    with pytest.raises(services.TripError):
        services.delete_trip(other_user, trip, version=1)

    services.delete_trip(user, trip, version=1)
    assert not selectors.trips_for(user).exists()


def test_a_deleted_trip_stays_in_the_database_for_recovery(user, trip):
    services.delete_trip(user, trip, version=1)

    trip.refresh_from_db()
    assert trip.deleted_at is not None


def test_a_trip_keeps_at_least_one_city(user, trip):
    stop = trip.stops.get()

    with pytest.raises(services.TripError):
        services.remove_stop(user, stop, version=1)

    assert TripCity.objects.filter(pk=stop.pk).exists()


def test_removing_one_of_several_cities(user, trip):
    porto = services.add_stop(
        user,
        trip,
        city_name="Porto",
        country="Portugal",
        starts_on=date(2027, 5, 4),
        ends_on=date(2027, 5, 6),
        language="en",
    )

    services.remove_stop(user, porto, version=1)

    assert [s.city.name_en for s in selectors.stops_of(trip)] == ["Lisbon"]
    assert ChangeLog.objects.filter(action="delete", entity_id=porto.pk).exists()


def test_editing_a_city_from_a_stale_page_is_refused(user, trip):
    stop = trip.stops.get()
    fields = {"country": "Portugal", "language": "en", "ends_on": date(2027, 5, 5)}
    services.update_stop(
        user, stop, version=1, city_name="Lisbon", starts_on=date(2027, 5, 2), **fields
    )

    with pytest.raises(services.StaleEdit):
        services.update_stop(
            user, stop, version=1, city_name="Sintra", starts_on=date(2027, 5, 1), **fields
        )


def test_leaving_a_trip_removes_access_at_once(other_user, trip, add_member):
    membership = add_member(other_user, TripMember.Role.EDITOR)
    assert selectors.trips_for(other_user).exists()

    membership.left_at = membership.joined_at
    membership.save()

    assert not selectors.trips_for(other_user).exists()


def test_a_person_has_one_active_membership_per_trip(other_user, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    with pytest.raises(IntegrityError), transaction.atomic():
        add_member(other_user, TripMember.Role.EDITOR)


def test_trips_split_into_coming_up_and_past(user, make_trip):
    past = make_trip(name="Last year", starts_on=date(2025, 1, 1), ends_on=date(2025, 1, 3))
    now = make_trip(name="This week", starts_on=date(2026, 12, 4), ends_on=date(2026, 12, 8))
    later = make_trip(name="Summer", starts_on=date(2027, 7, 1), ends_on=date(2027, 7, 9))

    current, old = selectors.split_by_date(list(selectors.trips_for(user)), today=date(2026, 12, 6))

    assert [t.pk for t in current] == [now.pk, later.pk]
    assert [t.pk for t in old] == [past.pk]
