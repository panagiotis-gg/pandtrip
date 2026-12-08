"""Greek and English names from Wikidata, for places the map knows only by their local name."""

from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import translation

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


def test_in_greek_an_english_name_comes_before_the_local_one():
    place = Place(name="Kościół Świętej Anny", name_en="St. Anne's Church")

    with translation.override("el"):
        assert place.display_name == "St. Anne's Church"
    place.name_el = "Ναός της Αγίας Άννας"
    with translation.override("el"):
        assert place.display_name == "Ναός της Αγίας Άννας"


def test_in_english_a_greek_name_is_never_used():
    place = Place(name="Kościół Świętej Anny", name_el="Ναός της Αγίας Άννας")

    with translation.override("en"):
        assert place.display_name == "Kościół Świętej Anny"
