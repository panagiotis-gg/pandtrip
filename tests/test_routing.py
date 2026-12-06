import json
import urllib.error
from datetime import date, time
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.places import services as place_services
from apps.trips import itinerary, routing, services
from apps.trips.models import ItineraryItem, TripMember

from .places_data import MUSEUM, PASTEIS, found

DAY = date(2027, 5, 2)


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def two_stops(user, trip):
    pasteis, _created = place_services.save_from_osm(user, found(PASTEIS))
    museum, _created = place_services.save_from_osm(user, found(MUSEUM))
    first = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(10), ends_at=time(11), saved_place=pasteis
    )
    second = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(11, 30), ends_at=time(13), saved_place=museum
    )
    return first, second


def day_items(trip):
    items = list(trip.items.filter(date=DAY).select_related("place"))
    itinerary.refresh_legs(items)
    return items


# Estimates and routes


def test_each_mode_has_its_own_estimate():
    a, b = found(PASTEIS), found(MUSEUM)

    times = {mode: routing.estimate(mode, a, b).minutes for mode in routing.Mode.values}

    assert times["walk"] > times["bike"]
    assert times["walk"] > times["car"]
    # Public transport and rides include waiting, so short hops aren't much faster than driving.
    assert times["transit"] >= times["car"] - 2
    assert routing.estimate("walk", a, b).source == routing.SOURCE_ESTIMATE


def test_a_place_without_a_pin_has_no_travel_time(user):
    kept = place_services.add_own_place(
        user, name="Kafeneio", category="eat", locality="", country="", address="", note=""
    )

    assert routing.travel("walk", found(PASTEIS), kept.place) is None


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def read(self, *args):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_with_a_key_walking_uses_a_real_route(settings):
    settings.ORS_API_KEY = "test-key"
    answer = {"routes": [{"summary": {"distance": 1834.2, "duration": 1380.0}}]}
    with patch("apps.trips.routing.urllib.request.urlopen") as urlopen:
        urlopen.return_value = FakeResponse(answer)
        leg = routing.travel("walk", found(PASTEIS), found(MUSEUM))
        again = routing.travel("walk", found(PASTEIS), found(MUSEUM))

    request = urlopen.call_args.args[0]
    assert request.full_url.endswith("/v2/directions/foot-walking")
    assert request.get_header("Authorization") == "test-key"
    assert json.loads(request.data)["coordinates"] == [[-9.2032, 38.6975], [-9.216, 38.6916]]
    assert leg == routing.Leg(minutes=23, metres=1834, source=routing.SOURCE_ROUTE)
    assert again == leg
    assert urlopen.call_count == 1  # the second answer came from the cache


def test_driving_by_route_still_counts_parking(settings):
    settings.ORS_API_KEY = "test-key"
    answer = {"routes": [{"summary": {"distance": 2000, "duration": 300}}]}
    with patch("apps.trips.routing.urllib.request.urlopen", return_value=FakeResponse(answer)):
        assert routing.travel("car", found(PASTEIS), found(MUSEUM)).minutes == 10


def test_public_transport_is_always_an_estimate(settings):
    settings.ORS_API_KEY = "test-key"
    with patch("apps.trips.routing.urllib.request.urlopen") as urlopen:
        leg = routing.travel("transit", found(PASTEIS), found(MUSEUM))

    urlopen.assert_not_called()
    assert leg.source == routing.SOURCE_ESTIMATE


def test_without_a_key_nothing_is_asked(settings):
    settings.ORS_API_KEY = ""
    with patch("apps.trips.routing.urllib.request.urlopen") as urlopen:
        leg = routing.travel("walk", found(PASTEIS), found(MUSEUM))

    urlopen.assert_not_called()
    assert leg.source == routing.SOURCE_ESTIMATE


def test_a_failed_route_falls_back_to_an_estimate(settings):
    settings.ORS_API_KEY = "test-key"
    with patch(
        "apps.trips.routing.urllib.request.urlopen", side_effect=urllib.error.URLError("down")
    ):
        leg = routing.travel("walk", found(PASTEIS), found(MUSEUM))

    assert leg.source == routing.SOURCE_ESTIMATE


def test_google_maps_links_use_the_leg_s_mode():
    url = routing.directions_url("transit", found(PASTEIS), found(MUSEUM))

    assert "travelmode=transit" in url
    assert "origin=38.6975%2C-9.2032" in url
    assert "destination=38.6916%2C-9.216" in url
    assert "travelmode=bicycling" in routing.directions_url("bike", None, found(MUSEUM))


def test_a_ride_opens_uber_at_the_stop():
    url = routing.ride_url(found(MUSEUM))

    assert url.startswith("https://m.uber.com/ul/?action=setPickup&pickup=my_location")
    assert "dropoff%5Blatitude%5D=38.6916" in url


# Legs on the plan


@pytest.mark.django_db
def test_legs_are_worked_out_and_kept_on_the_stop(trip, two_stops):
    first, second = day_items(trip)

    second.refresh_from_db()
    assert second.leg_from_id == first.place_id
    assert second.leg_mode == "walk"
    assert second.leg_minutes > 0
    assert first.leg_minutes is None


@pytest.mark.django_db
def test_a_kept_leg_is_not_worked_out_again(trip, two_stops):
    day_items(trip)

    with patch("apps.trips.routing.travel") as travel:
        day_items(trip)

    travel.assert_not_called()


@pytest.mark.django_db
def test_changing_the_mode_redoes_the_leg(user, trip, two_stops):
    _first, second = day_items(trip)
    walking = ItineraryItem.objects.get(pk=second.pk).leg_minutes

    itinerary.set_mode(user, second, version=second.version, mode="car")
    day_items(trip)

    driven = ItineraryItem.objects.get(pk=second.pk)
    assert driven.leg_mode == "car"
    assert driven.leg_minutes < walking


@pytest.mark.django_db
def test_moving_the_first_stop_away_redoes_the_next_leg(user, trip, two_stops):
    first, second = two_stops
    day_items(trip)
    itinerary.update_item(
        user,
        first,
        version=first.version,
        date=date(2027, 5, 3),
        starts_at=time(10),
        ends_at=time(11),
        title="",
        note="",
    )

    day_items(trip)

    second.refresh_from_db()
    assert second.leg_minutes is None


@pytest.mark.django_db
def test_a_made_up_mode_is_refused(user, trip, two_stops):
    with pytest.raises(services.TripError):
        itinerary.set_mode(user, two_stops[1], version=1, mode="teleport")


@pytest.mark.django_db
def test_a_viewer_cannot_change_the_mode(other_user, trip, two_stops, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    with pytest.raises(services.TripError):
        itinerary.set_mode(other_user, two_stops[1], version=1, mode="car")


@pytest.mark.django_db
def test_slow_travel_for_the_time_planned_is_flagged_by_mode(user, trip, two_stops):
    from django.utils import translation

    first, second = two_stops
    itinerary.update_item(
        user,
        second,
        version=second.version,
        date=DAY,
        starts_at=time(11, 5),
        ends_at=time(13),
        title="",
        note="",
    )
    items = day_items(trip)
    with translation.override("en"):
        warnings = itinerary.day_warnings(items)

    assert "(on foot), but only 5 planned" in warnings[second.pk][0]


# Screens


@pytest.mark.django_db
def test_the_day_shows_each_leg_with_its_links(owner_client, trip, two_stops):
    content = owner_client.get(
        reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    ).content.decode()

    assert "travelmode=walking" in content
    assert "(estimate)" in content
    assert "data-autosubmit" in content


@pytest.mark.django_db
def test_choosing_a_mode_from_the_day(owner_client, trip, two_stops):
    second = two_stops[1]

    response = owner_client.post(
        reverse("trips:item_mode", args=[trip.pk, second.pk]), {"mode": "ride", "version": 1}
    )

    assert response["Location"].endswith(f"#item-{second.pk}")
    content = owner_client.get(
        reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    ).content.decode()
    assert "m.uber.com" in content


@pytest.mark.django_db
def test_the_trip_page_reminds_to_download_each_city_until_done(owner_client, trip):
    stop = trip.stops.get()
    url = reverse("trips:detail", args=[trip.pk])
    assert "Lisbon: downloaded" in owner_client.get(url).content.decode()

    owner_client.post(reverse("trips:stop_offline_map", args=[trip.pk, stop.pk]), {"done": "1"})

    stop.refresh_from_db()
    assert stop.offline_map_at is not None
    assert "Lisbon: downloaded" not in owner_client.get(url).content.decode()


@pytest.mark.django_db
def test_someone_outside_the_trip_cannot_tick_its_offline_map(client, other_user, trip):
    client.force_login(other_user)
    stop = trip.stops.get()

    response = client.post(
        reverse("trips:stop_offline_map", args=[trip.pk, stop.pk]), {"done": "1"}
    )

    assert response.status_code == 404
