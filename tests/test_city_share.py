"""Sharing one city's plan with someone visiting it later: a read-only link, without an account,
that can be turned off, with the sharer's notes only when they choose."""

from datetime import date, time

import pytest
from django.urls import reverse

from apps.places.models import Place, SavedPlace
from apps.trips import itinerary, services
from apps.trips.models import ItineraryItem, TripMember

from .conftest import make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def stop(trip):
    return trip.stops.get()


def plan(user, trip, name, *, day=date(2027, 5, 2), at=time(10, 0), note="", saved_note=""):
    place = Place.objects.create(
        name=name, category="see", lat=38.71, lon=-9.14, locality="Lisbon", source="own"
    )
    saved = SavedPlace.objects.create(user=user, place=place, category="museum", note=saved_note)
    return itinerary.add_item(
        user,
        trip,
        date=day,
        starts_at=at,
        ends_at=time(at.hour + 1, 0),
        saved_place=saved,
        note=note,
    )


def share(client, trip, stop, **data):
    return client.post(reverse("trips:city_share", args=[trip.pk, stop.pk]), data)


def test_anyone_with_the_link_sees_the_days(owner_client, client, user, trip, stop):
    done = plan(user, trip, "Castle", at=time(10, 0))
    plan(user, trip, "Tiles", at=time(12, 0))
    itinerary.set_done(user, done, version=done.version, done=True)
    share(owner_client, trip, stop)
    stop.refresh_from_db()

    client.logout()
    page = client.get(reverse("trips:city_shared", args=[stop.share_token]))

    text = page.content.decode()
    assert page.status_code == 200
    assert page["X-Robots-Tag"] == "noindex"
    assert "Castle" in text
    assert "Tiles" in text
    assert "1 μέρος με επίσκεψη" in text
    assert "google.com/maps" in text


def test_skipped_stops_and_transport_are_left_out(owner_client, client, user, trip, stop):
    skipped = plan(user, trip, "Skipped one")
    itinerary.skip_item(user, skipped, version=skipped.version)
    itinerary.add_transport(
        user,
        trip,
        date=date(2027, 5, 1),
        starts_at=time(9, 0),
        ends_at=time(11, 0),
        kind="flight",
        reference="A3 1",
        origin="Athens",
        destination="Lisbon",
    )
    share(owner_client, trip, stop)
    stop.refresh_from_db()

    text = client.get(reverse("trips:city_shared", args=[stop.share_token])).content.decode()

    assert "Skipped one" not in text and "A3 1" not in text


def test_notes_go_only_when_chosen_and_only_the_sharers(owner_client, user, trip, stop):
    plan(user, trip, "Castle", note="Go early", saved_note="My secret tip")
    friend = make_user("Friend")
    TripMember.objects.create(trip=trip, user=friend, role=TripMember.Role.EDITOR)
    plan(friend, trip, "Bakery", at=time(14, 0), saved_note="Friend's private note")
    url = reverse(
        "trips:city_shared", args=[services.share_city(user, stop, notes=False).share_token]
    )

    assert "My secret tip" not in owner_client.get(url).content.decode()

    share(owner_client, trip, stop, notes="1")
    text = owner_client.get(url).content.decode()
    assert "Go early" in text and "My secret tip" in text
    assert "Friend&#x27;s private note" not in text and "Friend's private note" not in text


def test_turning_it_off_breaks_the_link(owner_client, client, trip, stop):
    share(owner_client, trip, stop)
    stop.refresh_from_db()
    url = reverse("trips:city_shared", args=[stop.share_token])

    share(owner_client, trip, stop, off="1")

    assert client.get(url).status_code == 404
    share(owner_client, trip, stop)
    stop.refresh_from_db()
    assert reverse("trips:city_shared", args=[stop.share_token]) != url


def test_the_link_stays_the_same_when_notes_change(owner_client, trip, stop):
    share(owner_client, trip, stop)
    stop.refresh_from_db()
    first = stop.share_token

    share(owner_client, trip, stop, notes="1")
    stop.refresh_from_db()

    assert stop.share_token == first and stop.share_notes


def test_a_deleted_trip_isnt_shared(owner_client, client, user, trip, stop):
    token = services.share_city(user, stop, notes=False).share_token
    services.delete_trip(user, trip, version=trip.version)

    assert client.get(reverse("trips:city_shared", args=[token])).status_code == 404


def test_only_editors_share(client, trip, stop):
    viewer = make_user("Viewer")
    TripMember.objects.create(trip=trip, user=viewer, role=TripMember.Role.VIEWER)
    client.force_login(viewer)

    response = share(client, trip, stop)

    assert response.status_code == 403
    stop.refresh_from_db()
    assert stop.share_token is None


def test_the_city_page_shows_the_link(owner_client, trip, stop):
    share(owner_client, trip, stop)
    stop.refresh_from_db()

    page = owner_client.get(reverse("trips:stop_edit", args=[trip.pk, stop.pk])).content.decode()

    assert f"/trips/shared/{stop.share_token}/" in page


def test_unknown_links_are_not_found(client):
    assert client.get(reverse("trips:city_shared", args=["nope"])).status_code == 404
    assert ItineraryItem.objects.count() == 0
