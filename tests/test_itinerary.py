from datetime import date, time

import pytest
from django.urls import reverse
from django.utils import translation

from apps.places import services as place_services
from apps.places.models import Category, SavedPlace
from apps.trips import itinerary, services
from apps.trips.models import ItineraryItem, TripMember

from .places_data import MUSEUM, PASTEIS, found

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)  # a Sunday, inside the Lisbon trip from the shared fixtures


@pytest.fixture
def pasteis(user):
    saved, _created = place_services.save_from_osm(user, found(PASTEIS))
    return saved


@pytest.fixture
def museum(user):
    saved, _created = place_services.save_from_osm(user, found(MUSEUM))
    return saved


def add(user, trip, saved=None, start=time(10), end=time(11), day=DAY, title=""):
    return itinerary.add_item(
        user, trip, date=day, starts_at=start, ends_at=end, saved_place=saved, title=title
    )


def refreshed(saved):
    saved.refresh_from_db()
    return saved.status


# Days


def test_a_trip_s_days_come_from_its_cities(user, trip):
    services.add_stop(
        user,
        trip,
        city_name="Porto",
        country="Portugal",
        starts_on=date(2027, 5, 4),
        ends_on=date(2027, 5, 5),
        language="en",
    )
    days = itinerary.trip_days(trip)

    assert list(days) == [date(2027, 5, d) for d in (1, 2, 3, 4, 5)]
    # The travel day belongs to both cities.
    assert [city.name_en for city in days[date(2027, 5, 4)]] == ["Lisbon", "Porto"]


def test_a_stop_must_be_on_one_of_the_trip_s_days(user, trip, pasteis):
    with pytest.raises(services.TripError):
        add(user, trip, pasteis, day=date(2027, 6, 1))


# The status loop


def test_planning_a_place_marks_it_scheduled(user, trip, pasteis):
    add(user, trip, pasteis)

    assert refreshed(pasteis) == SavedPlace.Status.SCHEDULED


def test_ticking_a_stop_off_marks_the_place_visited_and_unticking_undoes_it(user, trip, pasteis):
    item = add(user, trip, pasteis)

    item = itinerary.set_done(user, item, version=1, done=True)
    assert refreshed(pasteis) == SavedPlace.Status.VISITED

    itinerary.set_done(user, item, version=2, done=False)
    assert refreshed(pasteis) == SavedPlace.Status.SCHEDULED


def test_removing_a_planned_stop_puts_the_place_back_on_the_list(user, trip, pasteis):
    item = add(user, trip, pasteis)

    itinerary.remove_item(user, item, version=1)

    assert refreshed(pasteis) == SavedPlace.Status.WANT


def test_a_place_planned_twice_stays_scheduled_when_one_is_removed(user, trip, pasteis):
    first = add(user, trip, pasteis)
    add(user, trip, pasteis, day=date(2027, 5, 3))

    itinerary.remove_item(user, first, version=1)

    assert refreshed(pasteis) == SavedPlace.Status.SCHEDULED


def test_removing_a_stop_already_visited_keeps_it_visited(user, trip, pasteis):
    item = add(user, trip, pasteis)
    item = itinerary.set_done(user, item, version=1, done=True)

    itinerary.remove_item(user, item, version=2)

    assert refreshed(pasteis) == SavedPlace.Status.VISITED


def test_planning_a_place_already_visited_leaves_it_visited(user, trip, pasteis):
    place_services.set_status(user, pasteis, version=1, status="visited")

    add(user, trip, pasteis)

    assert refreshed(pasteis) == SavedPlace.Status.VISITED


def test_a_stop_without_a_place_needs_a_title(user, trip):
    with pytest.raises(services.TripError):
        add(user, trip)

    assert add(user, trip, title="Lunch").display_name == "Lunch"


def test_only_my_own_saved_places_can_be_planned(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    theirs, _created = place_services.save_from_osm(other_user, found(PASTEIS))

    with pytest.raises(services.TripError):
        add(user, trip, theirs)


def test_a_viewer_cannot_plan(other_user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    with pytest.raises(services.TripError):
        add(other_user, trip, title="Lunch")


def test_moving_a_stop_to_another_day_and_time(user, trip, pasteis):
    item = add(user, trip, pasteis)

    moved = itinerary.update_item(
        user,
        item,
        version=1,
        date=date(2027, 5, 3),
        starts_at=time(15),
        ends_at=time(16),
        title="",
        note="Before the crowds",
    )

    assert (moved.date, moved.starts_at, moved.note) == (
        date(2027, 5, 3),
        time(15),
        "Before the crowds",
    )


def test_a_stale_edit_of_a_stop_is_refused(user, trip, pasteis):
    item = add(user, trip, pasteis)
    itinerary.set_done(user, item, version=1, done=True)

    with pytest.raises(services.StaleEdit):
        itinerary.remove_item(user, item, version=1)


# Warnings


def warnings_for(trip, day=DAY):
    items = list(trip.items.filter(date=day).select_related("place"))
    itinerary.refresh_legs(items)
    with translation.override("en"):
        return itinerary.day_warnings(items), items


def test_overlapping_stops_are_flagged(user, trip):
    add(user, trip, title="Breakfast", start=time(9), end=time(10))
    add(user, trip, title="Tour", start=time(9, 30), end=time(11))

    warnings, items = warnings_for(trip)

    assert warnings[items[0].pk] == []
    assert warnings[items[1].pk] == ["Starts before Breakfast ends."]


def test_a_visit_when_the_place_is_closed_is_flagged(user, trip, pasteis):
    # Pastéis de Belém opens 08:00-23:00 every day in the test data.
    early = add(user, trip, pasteis, start=time(7), end=time(7, 30))

    warnings, _items = warnings_for(trip)

    assert warnings[early.pk] == ["Closed at this time, according to its opening hours."]


def test_a_visit_running_past_closing_says_when_it_closes(user, trip, pasteis):
    late = add(user, trip, pasteis, start=time(22, 30), end=time(23, 30))

    warnings, _items = warnings_for(trip)

    assert warnings[late.pk] == ["Closes at 23:00, before this visit ends."]


def test_too_little_time_to_walk_between_stops_is_flagged(user, trip, pasteis, museum):
    # About 1.1 km apart in a straight line: roughly 20 minutes on foot.
    add(user, trip, pasteis, start=time(10), end=time(11))
    museum_visit = add(user, trip, museum, start=time(11, 5), end=time(13))

    warnings, _items = warnings_for(trip)

    assert len(warnings[museum_visit.pk]) == 1
    assert (
        "minutes from Pastéis de Belém (on foot), but only 5 planned"
        in warnings[museum_visit.pk][0]
    )


def test_enough_time_to_walk_raises_nothing(user, trip, pasteis, museum):
    add(user, trip, pasteis, start=time(10), end=time(11))
    add(user, trip, museum, start=time(11, 45), end=time(13))

    warnings, _items = warnings_for(trip)

    assert not any(warnings.values())


def test_places_without_hours_or_pins_raise_nothing(user, trip):
    kept = place_services.add_own_place(
        user, name="Kafeneio", category=Category.EAT, locality="", country="", address="", note=""
    )
    add(user, trip, title="Lunch", start=time(12), end=time(13))
    add(user, trip, kept, start=time(13), end=time(14))

    warnings, _items = warnings_for(trip)

    assert not any(warnings.values())


# Screens


def test_the_trip_page_lists_its_days_with_counts(owner_client, user, trip):
    add(user, trip, title="Breakfast", start=time(9), end=time(10))
    add(user, trip, title="Tour", start=time(9, 30), end=time(11))

    content = owner_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()

    assert reverse("trips:day", args=[trip.pk, "2027-05-02"]) in content
    assert "2 stops" in content
    assert "1 to check" in content


def test_adding_a_saved_place_to_a_day_with_a_usual_length(owner_client, trip, museum):
    url = reverse("trips:day", args=[trip.pk, DAY.isoformat()])

    response = owner_client.post(url, {"saved_place": museum.pk, "starts_at": "10:00"})

    assert response["Location"] == url
    item = ItineraryItem.objects.get()
    assert (item.starts_at, item.ends_at) == (time(10), time(12))  # museums get two hours


def test_the_day_page_offers_places_in_that_city_first(owner_client, user, trip, pasteis):
    elsewhere = place_services.add_own_place(
        user,
        name="Aaa in Athens",
        category="eat",
        locality="Athens",
        country="",
        address="",
        note="",
    )
    pasteis.place.locality = "Lisbon"
    pasteis.place.save()

    content = owner_client.get(
        reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    ).content.decode()

    assert content.index("Pastéis de Belém") < content.index("Aaa in Athens")
    assert str(elsewhere.pk) in content


def test_the_day_page_shows_warnings(owner_client, user, trip, pasteis):
    add(user, trip, pasteis, start=time(7), end=time(7, 30))

    content = owner_client.get(
        reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    ).content.decode()

    assert "Closed at this time" in content


def test_a_day_outside_the_trip_does_not_exist(owner_client, trip):
    assert owner_client.get(reverse("trips:day", args=[trip.pk, "2027-06-01"])).status_code == 404
    assert owner_client.get(reverse("trips:day", args=[trip.pk, "not-a-day"])).status_code == 404


def test_ticking_off_and_removing_from_the_day_page(owner_client, user, trip, pasteis):
    item = add(user, trip, pasteis)

    owner_client.post(
        reverse("trips:item_done", args=[trip.pk, item.pk]), {"version": 1, "done": "1"}
    )
    assert refreshed(pasteis) == SavedPlace.Status.VISITED

    owner_client.post(reverse("trips:item_remove", args=[trip.pk, item.pk]), {"version": 2})
    assert not ItineraryItem.objects.exists()


def test_editing_a_stop_moves_it(owner_client, user, trip, pasteis):
    item = add(user, trip, pasteis)

    response = owner_client.post(
        reverse("trips:item_edit", args=[trip.pk, item.pk]),
        {"date": "2027-05-03", "starts_at": "16:00", "ends_at": "17:00", "note": "", "version": 1},
    )

    assert response["Location"] == reverse("trips:day", args=[trip.pk, "2027-05-03"])


def test_a_viewer_sees_the_day_but_cannot_change_it(client, other_user, user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)
    item = add(user, trip, title="Lunch")
    client.force_login(other_user)

    page = client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()

    assert "Lunch" in page
    assert reverse("trips:item_edit", args=[trip.pk, item.pk]) not in page
    url = reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    assert client.post(url, {"title": "Sneaky", "starts_at": "10:00"}).status_code == 403
    assert client.get(reverse("trips:item_edit", args=[trip.pk, item.pk])).status_code == 403


def test_someone_outside_the_trip_cannot_see_its_days(client, other_user, trip):
    client.force_login(other_user)

    assert client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).status_code == 404
