"""Google Maps links (also a phone's short links), map search, and a place's card on the map."""

from unittest import mock

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.places import maplinks, services
from apps.places.models import Category, Place, SavedPlace

from .places_data import PASTEIS, found

pytestmark = pytest.mark.django_db

SHORT = "https://maps.app.goo.gl/AbC123xyz"
LONG = "https://www.google.com/maps/place/Taverna/@37.9715,23.7257,17z/data=!3m1!4b1"


def kept_from_google(user):
    place = Place.objects.create(
        name="Taverna", category=Category.OTHER, source=Place.Source.GOOGLE
    )
    return SavedPlace.objects.create(user=user, place=place, category=Category.OTHER)


@pytest.mark.parametrize(
    ("url", "short"),
    [
        (SHORT, True),
        ("http://goo.gl/maps/abc", True),
        ("https://goo.gl/other", False),
        ("https://maps.app.goo.gl.evil.example/x", False),
        ("ftp://maps.app.goo.gl/x", False),
        (LONG, False),
    ],
)
def test_only_google_s_short_links_count_as_short(url, short):
    assert maplinks.is_short(url) is short


def test_a_link_is_found_inside_shared_text():
    assert maplinks.find_link(f"Taverna\n{SHORT}.") == SHORT


def test_a_short_link_is_followed_to_the_long_one():
    with mock.patch.object(maplinks, "_next_hop", return_value=LONG) as hop:
        assert maplinks.position(f"Taverna {SHORT}") == (37.9715, 23.7257)
    hop.assert_called_once_with(SHORT)


def test_only_the_short_link_host_is_ever_contacted():
    # A short link pointing at another short link is followed; anything else is only read.
    with mock.patch.object(
        maplinks, "_next_hop", side_effect=["https://goo.gl/maps/next", "https://example.com/@1,2"]
    ) as hop:
        assert maplinks.expand(SHORT) == "https://example.com/@1,2"
    assert [call.args[0] for call in hop.call_args_list] == [SHORT, "https://goo.gl/maps/next"]

    with mock.patch.object(maplinks, "_next_hop") as hop:
        maplinks.expand(LONG)
    hop.assert_not_called()


def test_a_place_gets_its_position_from_a_short_link(owner_client, user):
    saved = kept_from_google(user)

    with mock.patch.object(maplinks, "_next_hop", return_value=LONG):
        owner_client.post(
            reverse("places:position", args=[saved.pk]),
            {"coordinates": f"Taverna {SHORT}", "locality": "Athens", "version": saved.version},
        )

    saved.place.refresh_from_db()
    assert (saved.place.lat, saved.place.lon) == (37.9715, 23.7257)


def test_a_short_link_that_cannot_be_opened_changes_nothing(owner_client, user):
    saved = kept_from_google(user)

    with mock.patch.object(maplinks, "_next_hop", side_effect=maplinks.Unavailable("down")):
        owner_client.post(
            reverse("places:position", args=[saved.pk]),
            {"coordinates": SHORT, "locality": "", "version": saved.version},
        )

    saved.place.refresh_from_db()
    assert saved.place.lat is None


def test_a_link_without_a_position_says_how_to_get_one():
    with pytest.raises(services.PlaceError, match="Share"):
        services.parse_coordinates("https://www.google.com/maps/place/Taverna")


def test_the_map_reads_links_and_numbers(owner_client):
    url = reverse("places:link_position")

    with mock.patch.object(maplinks, "_next_hop", return_value=LONG):
        assert owner_client.post(url, {"text": SHORT}).json() == {"lat": 37.9715, "lon": 23.7257}
    assert owner_client.post(url, {"text": "38.7, -9.1"}).json() == {"lat": 38.7, "lon": -9.1}
    assert "error" in owner_client.post(url, {"text": "nowhere"}).json()
    assert owner_client.get(url).status_code == 405


def test_reading_links_needs_a_sign_in(client):
    assert client.post(reverse("places:link_position"), {"text": SHORT}).status_code == 302


def test_a_place_s_card_on_the_map_has_its_photo_text_and_listen(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    Place.objects.filter(pk=saved.place_id).update(
        image_url="https://upload.wikimedia.org/x.jpg",
        descriptions={
            "en": {"text": "Custard tarts since 1837.", "url": "https://w/x", "title": "P"}
        },
        info_checked_at=timezone.now(),
    )

    content = owner_client.get(reverse("places:card", args=[saved.pk])).content.decode()

    assert "https://upload.wikimedia.org/x.jpg" in content
    assert "Custard tarts since 1837." in content
    assert f'data-listen="card-description-{saved.pk}"' in content


def test_someone_else_s_card_is_not_shown(client, other_user, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    client.force_login(other_user)

    assert client.get(reverse("places:card", args=[saved.pk])).status_code == 404


def test_the_map_has_a_search_bar(owner_client):
    content = owner_client.get(reverse("map")).content.decode()

    assert 'id="map-q"' in content and 'id="map-results"' in content
    assert reverse("places:link_position") in content


# Searching OpenStreetMap from the map

VIEW = {"west": "-9.20", "south": "38.68", "east": "-9.10", "north": "38.75"}


def test_the_map_searches_openstreetmap_near_what_is_on_screen(owner_client):
    with mock.patch("apps.places.osm.search", return_value=[found(PASTEIS)]) as search:
        data = owner_client.get(reverse("places:map_search"), {"q": "pasteis", **VIEW}).json()

    assert search.call_args.kwargs["view"] == (-9.2, 38.68, -9.1, 38.75)
    [result] = data["results"]
    assert (result["osm_id"], result["saved_id"]) == (PASTEIS["osm_id"], None)


def test_a_place_already_saved_is_marked_in_the_results(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with mock.patch("apps.places.osm.search", return_value=[found(PASTEIS)]):
        data = owner_client.get(reverse("places:map_search"), {"q": "pasteis"}).json()

    assert data["results"][0]["saved_id"] == saved.pk


def test_a_map_area_that_cannot_be_read_is_ignored(owner_client):
    with mock.patch("apps.places.osm.search", return_value=[]) as search:
        owner_client.get(reverse("places:map_search"), {"q": "x", "west": "a", "south": "1"})

    assert search.call_args.kwargs["view"] is None


def test_a_place_found_on_the_map_is_saved_as_the_map_has_it(owner_client, user):
    with mock.patch("apps.places.osm.search", return_value=[found(PASTEIS)]):
        data = owner_client.post(
            reverse("places:map_save"),
            {"q": "pasteis", **VIEW, "osm_type": "node", "osm_id": PASTEIS["osm_id"]},
        ).json()

    saved = SavedPlace.objects.get(user=user)
    assert data == {"id": saved.pk, "url": reverse("places:detail", args=[saved.pk])}
    assert saved.place.name == found(PASTEIS).name


def test_a_place_the_search_no_longer_finds_is_not_saved(owner_client, user):
    with mock.patch("apps.places.osm.search", return_value=[]):
        data = owner_client.post(
            reverse("places:map_save"), {"q": "pasteis", "osm_type": "node", "osm_id": "1"}
        ).json()

    assert "error" in data
    assert not SavedPlace.objects.filter(user=user).exists()


def test_map_search_needs_a_sign_in(client):
    assert client.get(reverse("places:map_search"), {"q": "x"}).status_code == 302


def test_the_app_is_always_light(owner_client):
    content = owner_client.get(reverse("map")).content.decode()

    assert '<html lang="en" data-bs-theme="light">' in content
    assert "prefers-color-scheme: dark" not in content
