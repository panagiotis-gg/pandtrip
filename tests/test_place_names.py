"""Greek and English names from Wikidata, for places the map knows only by their local name."""

from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse

from apps.places import services, wiki
from apps.places.models import Place

from .places_data import MUSEUM, found

pytestmark = pytest.mark.django_db

LABELS = {
    "entities": {
        "Q123": {
            "labels": {
                "el": {"language": "el", "value": "Ναυτικό Μουσείο"},
                "en": {"language": "en", "value": "Navy Museum"},
            }
        }
    }
}


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()
    yield
    cache.clear()


def polish_museum(**extra):
    return found(
        {**MUSEUM, "name": "Muzeum Marynarki", "namedetails": {"name": "Muzeum Marynarki"}, **extra}
    )


def test_search_results_get_names_from_wikidata(owner_client):
    result = polish_museum(extratags={"wikidata": "Q123"})
    with (
        patch("apps.places.osm.search", return_value=[result]),
        patch("apps.places.wiki._fetch_labels", return_value=LABELS),
    ):
        data = owner_client.get(reverse("places:map_search"), {"q": "muzeum"}).json()

    assert data["results"][0]["name"] == "Navy Museum"


def test_a_saved_place_keeps_the_names(user):
    with patch("apps.places.wiki._fetch_labels", return_value=LABELS):
        saved, _created = services.save_from_osm(
            user, polish_museum(extratags={"wikidata": "Q123"})
        )

    assert (saved.place.name_el, saved.place.name_en) == ("Ναυτικό Μουσείο", "Navy Museum")


def test_saving_again_without_names_keeps_them(user):
    with patch("apps.places.wiki._fetch_labels", return_value=LABELS):
        services.save_from_osm(user, polish_museum(extratags={"wikidata": "Q123"}))
    services.save_from_osm(user, polish_museum())

    place = Place.objects.get()
    assert (place.name_el, place.name_en) == ("Ναυτικό Μουσείο", "Navy Museum")


def test_names_are_asked_for_once_and_kept():
    with patch("apps.places.wiki._fetch_labels", return_value=LABELS) as fetch:
        wiki.labels(["Q123"])
        wiki.labels(["Q123"])

    assert fetch.call_count == 1


def test_without_wikidata_the_search_still_works():
    result = polish_museum(extratags={"wikidata": "Q123"})
    with patch("apps.places.wiki._fetch_labels", side_effect=wiki.Unavailable("down")):
        [same] = wiki.with_names([result])

    assert same.name == "Muzeum Marynarki"
    assert same.name_en == ""


def test_the_command_names_places_saved_before(user):
    services.save_from_osm(user, polish_museum(extratags={"wikidata": "Q123"}))
    assert Place.objects.get().name_en == ""

    with patch("apps.places.wiki._fetch_labels", return_value=LABELS):
        call_command("fill_place_names", verbosity=0)

    assert Place.objects.get().name_el == "Ναυτικό Μουσείο"
