"""Where the group stays in each city of a trip."""

import pytest
from django.urls import reverse

from apps.travel import snapshot
from apps.travel.views import map_text
from apps.trips.models import TripMember

pytestmark = pytest.mark.django_db

ALFAMA = {"lat": "38.7117", "lon": "-9.13"}


def stay_url(trip):
    stop = trip.stops.get()
    return stop, reverse("trips:stop_stay", args=[trip.pk, stop.pk])


def test_the_map_sets_a_stay_for_a_city(owner_client, trip, user):
    stop, url = stay_url(trip)

    response = owner_client.post(url, {"via": "map", "name": "Alfama flat", **ALFAMA})

    assert response.json() == {"ok": True, "stop_id": stop.pk, "message": "Stay saved for Lisbon."}
    stop.refresh_from_db()
    assert (stop.stay_name, stop.stay_lat, stop.stay_lon) == ("Alfama flat", 38.7117, -9.13)
    stays = snapshot.build(user)["trips"][0]["stays"]
    assert stays == [
        {
            "stop_id": stop.pk,
            "city": "Lisbon",
            "starts_on": "2027-05-01",
            "ends_on": "2027-05-04",
            "name": "Alfama flat",
            "lat": 38.7117,
            "lon": -9.13,
        }
    ]


def test_the_city_page_takes_a_google_maps_link(owner_client, trip):
    stop, url = stay_url(trip)
    link = "https://www.google.com/maps/place/Alfama/@38.7117,-9.1300,17z"

    response = owner_client.post(url, {"name": "Flat", "location": link})

    assert response["Location"] == reverse("trips:stop_edit", args=[trip.pk, stop.pk])
    stop.refresh_from_db()
    assert (round(stop.stay_lat, 4), round(stop.stay_lon, 4)) == (38.7117, -9.13)
    page = owner_client.get(response["Location"]).content.decode()
    assert "Flat" in page


def test_renaming_keeps_the_position(owner_client, trip):
    stop, url = stay_url(trip)
    owner_client.post(url, {"via": "map", "name": "Flat", **ALFAMA})

    owner_client.post(url, {"name": "Alfama flat", "location": ""})

    stop.refresh_from_db()
    assert (stop.stay_name, stop.stay_lat) == ("Alfama flat", 38.7117)


def test_a_stay_can_be_removed(owner_client, trip):
    stop, url = stay_url(trip)
    owner_client.post(url, {"via": "map", **ALFAMA})

    owner_client.post(url, {"via": "map", "clear": "1"})

    stop.refresh_from_db()
    assert not stop.has_stay


@pytest.mark.parametrize(
    "fields",
    [{"lat": "100", "lon": "0"}, {"lat": "x", "lon": "1"}, {"location": "somewhere nice"}, {}],
)
def test_a_wrong_position_is_refused(owner_client, trip, fields):
    stop, url = stay_url(trip)

    response = owner_client.post(url, {"via": "map", **fields})

    assert "error" in response.json()
    stop.refresh_from_db()
    assert not stop.has_stay


def test_a_viewer_cannot_set_the_stay(client, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)
    client.force_login(other_user)
    stop, url = stay_url(trip)

    assert client.post(url, {"via": "map", **ALFAMA}).status_code == 403
    stop.refresh_from_db()
    assert not stop.has_stay


def test_someone_else_s_trip_is_not_found(client, other_user, trip):
    client.force_login(other_user)
    _stop, url = stay_url(trip)

    assert client.post(url, {"via": "map", **ALFAMA}).status_code == 404


def test_a_member_sees_the_group_s_stay(client, other_user, trip, add_member, owner_client):
    add_member(other_user, TripMember.Role.EDITOR)
    _stop, url = stay_url(trip)
    owner_client.post(url, {"via": "map", "name": "Alfama flat", **ALFAMA})

    stays = snapshot.build(other_user)["trips"][0]["stays"]

    assert stays[0]["name"] == "Alfama flat"


def test_the_map_knows_where_to_send_a_stay():
    url = map_text()["stay_url"]

    assert "/0/cities/0/" in url
