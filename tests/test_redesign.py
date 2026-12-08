"""The map, editable pins, flights and trains in the plan, Google ratings and "add to a day"."""

import uuid
from datetime import date, time
from unittest import mock

import pytest
from django.urls import reverse
from django.utils import translation

from apps.places import ratings
from apps.places import services as place_services
from apps.places.models import GoogleUsage, Place
from apps.travel import snapshot, sync
from apps.travel.models import LocationPin
from apps.trips import itinerary
from apps.trips.models import ItineraryItem

from .places_data import PASTEIS, found

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)


def op(kind, **fields):
    return {"op_id": str(uuid.uuid4()), "kind": kind, **fields}


@pytest.fixture
def pasteis(user):
    saved, _created = place_services.save_from_osm(user, found(PASTEIS))
    return saved


def flight(user, trip, **overrides):
    fields = {
        "date": DAY,
        "starts_at": time(10, 0),
        "ends_at": time(12, 30),
        "kind": "flight",
        "reference": "A3 4126",
        "origin": "Athens",
        "destination": "Lisbon",
        "access_minutes": 40,
        "travel_mode": "ride",
    }
    return itinerary.add_transport(user, trip, **{**fields, **overrides})


# Pins edited on the map


def test_a_pin_can_be_moved_renamed_and_made_a_parking_spot(user):
    pin_id = str(uuid.uuid4())
    sync.apply_all(user, [op("pin_add", client_id=pin_id, lat=1, lon=1, accuracy=30)])

    [result] = sync.apply_all(
        user,
        [
            op(
                "pin_update",
                client_id=pin_id,
                lat=38.7,
                lon=-9.1,
                label="Level -2",
                kind_of_pin="car",
            )
        ],
    )

    assert result["status"] == "applied"
    pin = LocationPin.objects.get()
    assert (pin.lat, pin.lon, pin.accuracy, pin.label, pin.kind) == (
        38.7,
        -9.1,
        None,
        "Level -2",
        "car",
    )
    with translation.override("en"):
        assert pin.get_kind_display() == "Parking"


def test_someone_else_s_pin_cannot_be_edited(user, other_user):
    pin_id = str(uuid.uuid4())
    sync.apply_all(user, [op("pin_add", client_id=pin_id, lat=1, lon=1)])

    [result] = sync.apply_all(other_user, [op("pin_update", client_id=pin_id, lat=2, lon=2)])

    assert result["status"] == "rejected"
    assert LocationPin.objects.get().lat == 1


def test_a_pin_moved_off_the_map_is_refused(user):
    pin_id = str(uuid.uuid4())
    sync.apply_all(user, [op("pin_add", client_id=pin_id, lat=1, lon=1)])

    [result] = sync.apply_all(user, [op("pin_update", client_id=pin_id, lat=91, lon=0)])

    assert result["status"] == "rejected"


def test_the_map_page_is_an_empty_shell(owner_client, user, trip):
    response = owner_client.get(reverse("map"))
    content = response.content.decode()

    assert response.status_code == 200
    assert 'id="map"' in content
    assert user.email not in content and trip.name not in content


def test_the_map_needs_a_sign_in(client):
    assert client.get(reverse("map")).status_code == 302


# Flights, trains and ferries


def test_a_flight_says_when_to_leave_be_there_and_be_out(user, trip):
    item = flight(user, trip)

    assert item.title == "Athens → Lisbon · A3 4126"
    assert item.at_terminal == time(8, 0)  # two hours early, by default
    assert item.leave_at == time(7, 20)
    assert item.out_at == time(13, 0)
    assert not item.arrives_next_day


def test_its_own_times_replace_the_usual_ones(user, trip):
    item = flight(user, trip, kind="train", buffer_minutes=10, exit_minutes=0)

    assert (item.at_terminal, item.out_at) == (time(9, 50), time(12, 30))


def test_an_overnight_journey_arrives_the_next_day(user, trip):
    assert flight(user, trip, starts_at=time(22, 0), ends_at=time(6, 0)).arrives_next_day


def test_a_stop_too_close_to_leaving_is_warned_about(user, trip, pasteis):
    stop = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(6, 30), ends_at=time(7, 45), saved_place=pasteis
    )
    item = flight(user, trip)

    with translation.override("en"):
        warnings = itinerary.day_warnings([stop, item])
        assert warnings[item.pk] == [f"To make it, leave {stop.display_name} by 07:20."]


def test_the_phone_gets_the_times_of_a_flight(user, trip):
    flight(user, trip)

    day = next(d for d in snapshot.build(user)["trips"][0]["days"] if d["date"] == DAY.isoformat())
    transport = day["items"][0]["transport"]

    assert (transport["leave_at"], transport["at_terminal"], transport["out_at"]) == (
        "07:20",
        "08:00",
        "13:00",
    )


def test_a_flight_is_added_and_edited_from_its_form(owner_client, trip):
    url = reverse("trips:transport_add", args=[trip.pk, DAY.isoformat()])
    data = {
        "kind": "ferry",
        "reference": "",
        "origin": "Piraeus",
        "destination": "Naxos",
        "date": DAY.isoformat(),
        "starts_at": "07:25",
        "ends_at": "13:00",
        "buffer_minutes": "",
        "travel_mode": "walk",
        "access_minutes": "",
        "exit_minutes": "",
        "note": "",
    }

    assert owner_client.get(url).status_code == 200
    assert owner_client.post(url, data).status_code == 302
    item = ItineraryItem.objects.get()
    assert (item.kind, item.at_terminal) == ("ferry", time(6, 55))

    edit = reverse("trips:item_edit", args=[trip.pk, item.pk])
    assert owner_client.get(edit).status_code == 200
    owner_client.post(edit, {**data, "starts_at": "08:00", "version": item.version})
    item.refresh_from_db()
    assert item.starts_at == time(8, 0)


def test_a_viewer_cannot_add_a_flight(client, other_user, trip, add_member):
    from apps.trips.models import TripMember

    add_member(other_user, TripMember.Role.VIEWER)
    client.force_login(other_user)

    response = client.get(reverse("trips:transport_add", args=[trip.pk, DAY.isoformat()]))

    assert response.status_code == 403


# Tabs, "add to a day"


def test_every_tab_opens_its_main_page_not_the_last_one(owner_client, trip):
    page = owner_client.get(reverse("trips:day", args=[trip.pk, "2027-05-02"]))

    tabs = page.content.decode().split('class="app-tabs"')[1].split("</nav>")[0]
    for url in ("travel:today", "trips:list", "map", "places:list"):
        assert f'href="{reverse(url)}"' in tabs


def test_the_old_current_trip_link_still_opens_the_trip_under_way(owner_client, trip):
    response = owner_client.get(reverse("trips:current"))

    assert response.status_code == 302
    assert str(trip.pk) in response["Location"]


def test_a_place_is_added_to_a_day_from_its_page(owner_client, trip, pasteis):
    page = owner_client.get(reverse("places:detail", args=[pasteis.pk])).content.decode()
    assert 'id="plan"' in page

    response = owner_client.post(
        reverse("trips:add_place"),
        {"trip": trip.pk, "day": DAY.isoformat(), "saved_place": pasteis.pk},
    )

    assert response["Location"] == reverse("places:detail", args=[pasteis.pk])
    item = ItineraryItem.objects.get()
    assert (item.date, item.saved_place) == (DAY, pasteis)


@pytest.mark.parametrize("bad", [{"trip": "x"}, {"saved_place": "1 OR 1"}, {"day": "soon"}])
def test_add_to_a_day_refuses_what_it_cannot_read(owner_client, trip, pasteis, bad):
    data = {"trip": trip.pk, "day": DAY.isoformat(), "saved_place": pasteis.pk, **bad}

    assert owner_client.post(reverse("trips:add_place"), data).status_code == 404
    assert not ItineraryItem.objects.exists()


def test_someone_else_s_place_cannot_be_added(client, other_user, trip, pasteis):
    client.force_login(other_user)

    response = client.post(
        reverse("trips:add_place"),
        {"trip": trip.pk, "day": DAY.isoformat(), "saved_place": pasteis.pk},
    )

    assert response.status_code == 404


def test_swiping_a_place_away_returns_to_the_list(owner_client, pasteis):
    listed = owner_client.get(reverse("places:list")).content.decode()
    assert f'data-swipe-left="#dismiss-{pasteis.pk}"' in listed
    assert f'id="dismiss-{pasteis.pk}"' in listed

    response = owner_client.post(
        reverse("places:status", args=[pasteis.pk]),
        {"status": "dismissed", "version": pasteis.version, "back": "list"},
    )

    assert response["Location"] == reverse("places:list")
    pasteis.refresh_from_db()
    assert pasteis.status == "dismissed"


# Google ratings


def google_answer(data):
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = __import__("json").dumps(data).encode()
    return response


@pytest.fixture
def google(settings):
    settings.GOOGLE_PLACES_API_KEY = "test-key"
    settings.GOOGLE_RATINGS_PER_DAY = 2
    with mock.patch("urllib.request.urlopen") as urlopen:
        yield urlopen


def test_without_a_key_ratings_stay_off(owner_client, pasteis, settings):
    settings.GOOGLE_PLACES_API_KEY = ""

    with pytest.raises(ratings.Unavailable):
        ratings.for_place(pasteis.place)
    assert "Show Google ratings" not in owner_client.get(reverse("places:list")).content.decode()


def test_the_first_lookup_searches_and_keeps_only_google_s_id(google, pasteis):
    google.return_value = google_answer(
        {"places": [{"id": "ChIJabc", "rating": 4.6, "userRatingCount": 812, "googleMapsUri": "u"}]}
    )

    rating = ratings.for_place(pasteis.place)

    assert (rating.stars, rating.count, rating.stars_text) == (4.6, 812, "★★★★★")
    assert Place.objects.get(pk=pasteis.place.pk).google_place_id == "ChIJabc"
    assert "searchText" in google.call_args.args[0].full_url


def test_later_lookups_use_the_kept_id(google, pasteis):
    Place.objects.filter(pk=pasteis.place.pk).update(google_place_id="ChIJabc")
    pasteis.place.refresh_from_db()
    google.return_value = google_answer({"rating": 3.9, "userRatingCount": 10})

    assert ratings.for_place(pasteis.place).stars == 3.9
    assert google.call_args.args[0].full_url.endswith("/places/ChIJabc")


def test_lookups_stop_at_the_daily_allowance(google, pasteis):
    google.return_value = google_answer({"places": []})

    ratings.for_place(pasteis.place)
    ratings.for_place(pasteis.place)
    with pytest.raises(ratings.Unavailable):
        ratings.for_place(pasteis.place)

    assert google.call_count == 2
    assert GoogleUsage.objects.get().count == 2
    assert ratings.left_today() == 0


def test_the_list_fills_each_row_with_its_rating(owner_client, google, pasteis):
    google.return_value = google_answer(
        {"places": [{"id": "ChIJabc", "rating": 4.2, "userRatingCount": 5}]}
    )

    content = owner_client.get(reverse("places:ratings"), {"id": [pasteis.pk, "x"]}).content
    content = content.decode()

    assert f'id="rating-{pasteis.pk}"' in content and "4.2" in content
    assert 'id="ratings-status"' in content


def test_the_list_shows_nothing_of_another_person_s_places(client, other_user, google, pasteis):
    client.force_login(other_user)

    content = client.get(reverse("places:ratings"), {"id": pasteis.pk}).content.decode()

    assert f"rating-{pasteis.pk}" not in content
    assert google.call_count == 0


# Removing from a day


def test_each_stop_and_journey_on_a_day_can_be_removed(owner_client, user, trip, pasteis):
    stop = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(9, 0), ends_at=time(10, 0), saved_place=pasteis
    )
    journey = flight(user, trip, starts_at=time(18, 0), ends_at=time(20, 0))

    page = owner_client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()

    for item in (stop, journey):
        assert reverse("trips:item_remove", args=[trip.pk, item.pk]) in page
    assert 'data-confirm="Remove ' in page

    owner_client.post(
        reverse("trips:item_remove", args=[trip.pk, stop.pk]), {"version": stop.version}
    )
    assert list(ItineraryItem.objects.all()) == [journey]
    pasteis.refresh_from_db()
    assert pasteis.status == "want"


def test_a_viewer_is_not_offered_remove(client, other_user, user, trip, pasteis, add_member):
    from apps.trips.models import TripMember

    stop = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(9, 0), ends_at=time(10, 0), saved_place=pasteis
    )
    add_member(other_user, TripMember.Role.VIEWER)
    client.force_login(other_user)

    page = client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()

    assert reverse("trips:item_remove", args=[trip.pk, stop.pk]) not in page


# Saving a spot on the map as a place to visit

REVERSE_CAFE = {**PASTEIS, "name": "Pastéis de Belém"}


def test_the_map_suggests_the_name_of_what_is_at_a_spot(owner_client):
    with mock.patch("apps.places.osm._fetch", return_value=REVERSE_CAFE) as fetch:
        data = owner_client.get(
            reverse("places:whats_here"), {"lat": "38.6975", "lon": "-9.2032"}
        ).json()

    assert data["name"] == found(PASTEIS).name
    assert fetch.call_args.kwargs["endpoint"] == "reverse"


def test_a_spot_with_no_named_place_suggests_nothing(owner_client):
    with mock.patch("apps.places.osm._fetch", return_value={"address": {"road": "Rua X"}}):
        data = owner_client.get(reverse("places:whats_here"), {"lat": "1", "lon": "2"}).json()

    assert data == {"name": ""}


def test_keeping_the_suggested_name_saves_the_map_s_place(owner_client, user):
    with mock.patch("apps.places.osm._fetch", return_value=REVERSE_CAFE):
        data = owner_client.post(
            reverse("places:map_add"),
            {
                "lat": "38.6975",
                "lon": "-9.2032",
                "name": found(PASTEIS).name,
                "category": "eat",
                "use_map": "1",
            },
        ).json()

    saved = place_services.SavedPlace.objects.get(pk=data["id"])
    assert (saved.user, saved.status, saved.place.source) == (user, "want", "osm")


def test_a_spot_saved_under_its_own_name_keeps_its_position(owner_client, user):
    answer = {"address": {"road": "Rua X", "city": "Lisboa", "country": "Portugal"}}
    with mock.patch("apps.places.osm._fetch", return_value=answer):
        data = owner_client.post(
            reverse("places:map_add"),
            {"lat": "38.70", "lon": "-9.14", "name": "Miradouro", "category": "see"},
        ).json()

    saved = place_services.SavedPlace.objects.get(pk=data["id"])
    place = saved.place
    assert (place.name, place.lat, place.lon, place.locality, place.source) == (
        "Miradouro",
        38.7,
        -9.14,
        "Lisboa",
        "own",
    )
    assert (saved.status, saved.category) == ("want", "see")
    assert saved.user == user


@pytest.mark.parametrize(
    "data",
    [
        {"lat": "38.7", "lon": "-9.1", "name": ""},
        {"lat": "95", "lon": "-9.1", "name": "X"},
        {"lat": "x", "lon": "-9.1", "name": "X"},
    ],
)
def test_a_spot_without_a_name_or_position_is_not_saved(owner_client, user, data):
    with mock.patch("apps.places.osm._fetch", return_value={}):
        answer = owner_client.post(reverse("places:map_add"), data).json()

    assert "error" in answer
    assert not place_services.SavedPlace.objects.filter(user=user).exists()


# The round + button on the trip page and on Today


def test_the_trip_page_has_an_add_button_that_opens_a_day(owner_client, trip):
    response = owner_client.get(reverse("trips:detail", args=[trip.pk]))
    page = response.content.decode()

    assert 'class="app-round-button"' in page
    assert 'id="trip-add-sheet"' in page
    assert "#add-sheet" in page
    assert reverse("trips:stop_add", args=[trip.pk]) in page


def test_a_viewer_sees_no_add_button_on_the_trip(client, other_user, trip, add_member):
    from apps.trips.models import TripMember

    add_member(other_user, TripMember.Role.VIEWER)
    client.force_login(other_user)

    page = client.get(reverse("trips:detail", args=[trip.pk])).content.decode()

    assert "app-round-button" not in page
    assert "trip-add-sheet" not in page


def test_today_knows_how_to_reach_a_day_page():
    from apps.travel.views import screen_text

    url = screen_text()["day_url"]

    assert "/0/" in url
    assert "DAY" in url
