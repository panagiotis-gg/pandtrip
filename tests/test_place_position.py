"""Giving a place kept from Google Maps, or added by hand, its position and city."""

import datetime
from unittest.mock import patch

import pytest
from django.urls import reverse

from apps.changelog.models import ChangeLog
from apps.places import services
from apps.places.models import Category, Place, SavedPlace
from apps.trips import itinerary

from .places_data import PASTEIS, found

pytestmark = pytest.mark.django_db


def kept_from_google(user, name="Taverna Klimataria"):
    place = Place.objects.create(
        name=name,
        category=Category.OTHER,
        source=Place.Source.GOOGLE,
        google_maps_url="https://maps.google.com/?cid=123",
    )
    return SavedPlace.objects.create(user=user, place=place, category=Category.OTHER)


def by_hand(user, name="Kafeneio"):
    return services.add_own_place(
        user, name=name, category=Category.EAT, locality="", country="", address="", note=""
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("37.9715, 23.7257", (37.9715, 23.7257)),
        ("37.9715 23.7257", (37.9715, 23.7257)),
        ("-33.86;151.21", (-33.86, 151.21)),
        ("https://www.google.com/maps/place/X/@38.70,-9.20,17z", (38.7, -9.2)),
    ],
)
def test_positions_are_read_from_numbers_or_a_google_maps_link(text, expected):
    assert services.parse_coordinates(text) == expected


@pytest.mark.parametrize("text", ["Athens", "95, 10", "10, 200", "0, 0", "https://example.com/x"])
def test_positions_off_the_map_are_refused(text):
    with pytest.raises(services.PlaceError):
        services.parse_coordinates(text)


def test_setting_the_position_and_city_of_a_place_kept_from_google(user):
    saved = kept_from_google(user)

    saved = services.set_position(
        user, saved, version=1, coordinates="37.9715, 23.7257", locality=" Athens "
    )

    place = Place.objects.get(pk=saved.place_id)
    assert (place.lat, place.lon, place.locality) == (37.9715, 23.7257, "Athens")
    assert place.has_location
    assert "athens" in place.search_key
    assert saved.version == 2
    assert ChangeLog.objects.filter(entity_type="places.place", action="update").exists()


def test_a_place_added_by_hand_can_be_given_a_position(user):
    saved = by_hand(user)

    services.set_position(user, saved, version=1, coordinates="39.56, 22.80", locality="Nafplio")

    assert Place.objects.get(pk=saved.place_id).has_location


def test_an_empty_position_clears_it(user):
    saved = by_hand(user)
    saved = services.set_position(user, saved, version=1, coordinates="39.5, 22.8", locality="")

    services.set_position(user, saved, version=2, coordinates="", locality="Nafplio")

    assert not Place.objects.get(pk=saved.place_id).has_location


def test_places_from_the_map_keep_the_map_s_position(user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with pytest.raises(services.PlaceError):
        services.set_position(user, saved, version=1, coordinates="1, 1", locality="")


def test_a_stale_position_edit_is_refused(user):
    saved = kept_from_google(user)

    with pytest.raises(services.StaleEdit):
        services.set_position(user, saved, version=7, coordinates="1, 1", locality="")


def test_travel_times_to_a_moved_place_are_worked_out_again(user, trip):
    first = by_hand(user, "First")
    second = by_hand(user, "Second")
    day = datetime.date(2027, 5, 1)
    itinerary.add_item(
        user,
        trip,
        date=day,
        starts_at=datetime.time(9),
        ends_at=datetime.time(10),
        saved_place=first,
    )
    item = itinerary.add_item(
        user,
        trip,
        date=day,
        starts_at=datetime.time(11),
        ends_at=datetime.time(12),
        saved_place=second,
    )
    type(item).objects.filter(pk=item.pk).update(
        leg_from=first.place, leg_mode="walk", leg_minutes=20, leg_source="estimate"
    )

    first.refresh_from_db()
    services.set_position(user, first, version=first.version, coordinates="38.7, -9.2", locality="")

    item.refresh_from_db()
    assert item.leg_from is None and item.leg_minutes is None


# Screens


def test_the_page_of_a_place_without_position_says_so_and_offers_to_set_it(owner_client, user):
    saved = kept_from_google(user)

    content = owner_client.get(reverse("places:detail", args=[saved.pk])).content.decode()

    assert "has no position yet" in content
    assert reverse("places:position", args=[saved.pk]) in content
    assert reverse("places:locate", args=[saved.pk]) in content


def test_map_places_offer_only_finding_the_right_one(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    content = owner_client.get(reverse("places:detail", args=[saved.pk])).content.decode()

    assert reverse("places:position", args=[saved.pk]) not in content
    assert "Wrong place?" in content


def test_saving_a_position_from_the_page(owner_client, user):
    saved = kept_from_google(user)

    response = owner_client.post(
        reverse("places:position", args=[saved.pk]),
        {
            "coordinates": "https://www.google.com/maps/@37.97,23.72,15z",
            "locality": "Athens",
            "version": 1,
        },
        follow=True,
    )

    assert "Position saved" in response.content.decode()
    assert Place.objects.get(pk=saved.place_id).lat == 37.97


def test_a_bad_position_is_explained(owner_client, user):
    saved = kept_from_google(user)

    response = owner_client.post(
        reverse("places:position", args=[saved.pk]),
        {"coordinates": "somewhere", "locality": "", "version": 1},
        follow=True,
    )

    assert "two numbers" in response.content.decode()
    assert not Place.objects.get(pk=saved.place_id).has_location


def test_someone_else_cannot_set_my_place_s_position(client, other_user, user):
    saved = kept_from_google(user)
    client.force_login(other_user)

    response = client.post(
        reverse("places:position", args=[saved.pk]),
        {"coordinates": "1, 1", "locality": "", "version": 1},
    )

    assert response.status_code == 404


def test_the_list_marks_places_without_position(owner_client, user):
    kept_from_google(user)

    assert "no position" in owner_client.get(reverse("places:list")).content.decode()


def test_finding_a_kept_place_on_the_map_searches_by_its_name(owner_client, user):
    saved = kept_from_google(user, "Pasteis")

    with patch("apps.places.views.osm.search", return_value=[found(PASTEIS)]) as search:
        content = owner_client.get(
            reverse("places:locate", args=[saved.pk]), {"q": "Pasteis", "near": "Lisboa"}
        ).content.decode()

    assert "Pastéis de Belém" in content
    assert search.call_args.args == ("Pasteis",)


def test_choosing_the_map_s_place_keeps_notes_and_takes_its_position(owner_client, user):
    saved = kept_from_google(user)
    SavedPlace.objects.filter(pk=saved.pk).update(note="Ask for the cod", status="visited")
    old_place = saved.place_id

    with patch("apps.places.views.osm.search", return_value=[found(PASTEIS)]):
        response = owner_client.post(
            reverse("places:locate", args=[saved.pk]),
            {"q": "pasteis", "near": "", "osm_type": "node", "osm_id": "1234567"},
        )

    saved.refresh_from_db()
    assert response["Location"] == reverse("places:detail", args=[saved.pk])
    assert saved.place.source == Place.Source.OSM and saved.place.has_location
    assert (saved.note, saved.status) == ("Ask for the cod", "visited")
    assert saved.place.google_maps_url == "https://maps.google.com/?cid=123"
    assert not Place.objects.filter(pk=old_place).exists()


def test_choosing_a_result_that_is_gone_explains(owner_client, user):
    saved = kept_from_google(user)

    with patch("apps.places.views.osm.search", return_value=[]):
        response = owner_client.post(
            reverse("places:locate", args=[saved.pk]),
            {"q": "pasteis", "osm_type": "node", "osm_id": "1"},
            follow=True,
        )

    assert "couldn&#x27;t be found again" in response.content.decode()
    assert Place.objects.get(pk=saved.place_id).source == Place.Source.GOOGLE
