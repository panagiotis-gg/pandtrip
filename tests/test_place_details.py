from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse
from django.utils import translation

from apps.places import nearby, services, wiki
from apps.places.models import Place, SavedPlace

from .places_data import MUSEUM, PASTEIS, found

pytestmark = pytest.mark.django_db

ENTITY = {
    "entities": {
        "Q123": {
            "claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Museu de Marinha.jpg"}}}]},
            "sitelinks": {
                "elwiki": {"title": "Ναυτικό Μουσείο Λισαβόνας"},
                "enwiki": {"title": "Navy Museum (Lisbon)"},
            },
        }
    }
}


def summary(lang, text):
    return {
        "type": "standard",
        "title": "x",
        "extract": text,
        "content_urls": {"mobile": {"page": f"https://{lang}.m.wikipedia.org/wiki/x"}},
    }


def fake_wikimedia(url):
    if "wikidata.org" in url:
        return ENTITY
    if url.startswith("https://el.wikipedia.org"):
        return summary("el", "Μουσείο για την ιστορία της ναυσιπλοΐας.")
    if url.startswith("https://en.wikipedia.org"):
        return summary("en", "A museum about Portuguese navigation.")
    return None


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def museum(user):
    data = {**MUSEUM, "extratags": {"wikidata": "Q123"}}
    saved, _created = services.save_from_osm(user, found(data))
    return saved


# Photos and descriptions


def test_search_results_keep_the_map_s_wikipedia_links():
    result = found({**MUSEUM, "extratags": {"wikidata": "Q123", "wikipedia": "pt:Museu"}})

    assert (result.wikidata, result.wikipedia) == ("Q123", "pt:Museu")
    assert found({**MUSEUM, "extratags": {"wikidata": "not-an-id"}}).wikidata == ""


def test_a_place_gets_a_photo_and_descriptions_in_both_languages(museum):
    with patch("apps.places.wiki._get_json", side_effect=fake_wikimedia):
        assert wiki.enrich(museum.place)

    place = Place.objects.get(pk=museum.place.pk)
    assert place.image_url == wiki.commons_thumb("Museu de Marinha.jpg")
    assert place.image_url.startswith("https://upload.wikimedia.org/wikipedia/commons/thumb/")
    assert "/500px-" in place.image_url
    assert place.image_credit_url == "https://commons.wikimedia.org/wiki/File:Museu_de_Marinha.jpg"
    assert place.description("el")[0] == "Μουσείο για την ιστορία της ναυσιπλοΐας."
    assert place.description("en")[2] == "en"


def test_a_missing_description_falls_back_to_the_other_language(museum):
    place = museum.place
    place.descriptions = {"en": {"text": "English only", "url": ""}}

    assert place.description("el") == ("English only", "", "en")


def test_a_place_is_looked_up_only_once(museum):
    with patch("apps.places.wiki._get_json", side_effect=fake_wikimedia) as get:
        wiki.enrich(museum.place)
        wiki.enrich(museum.place)

    assert get.call_count == 3  # Wikidata, then the Greek and the English summary


def test_a_failed_lookup_is_tried_again_next_time(museum):
    with patch("apps.places.wiki._get_json", side_effect=wiki.Unavailable("down")):
        assert not wiki.enrich(museum.place)

    assert Place.objects.get(pk=museum.place.pk).info_checked_at is None


def test_places_saved_before_links_were_kept_ask_the_map_for_them(user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    with (
        patch("apps.places.wiki.osm_tags", return_value=("Q123", "")) as tags,
        patch("apps.places.wiki._get_json", side_effect=fake_wikimedia),
    ):
        wiki.enrich(saved.place)

    tags.assert_called_once()
    assert Place.objects.get(pk=saved.place.pk).wikidata == "Q123"


def test_places_without_any_link_are_checked_and_left_without_a_photo(user):
    kept = services.add_own_place(
        user, name="Kafeneio", category="eat", locality="", country="", address="", note=""
    )
    with patch("apps.places.wiki._get_json") as get:
        assert not wiki.enrich(kept.place)

    get.assert_not_called()
    assert Place.objects.get(pk=kept.place.pk).info_checked_at is not None


def test_commons_thumbnails_use_wikimedia_s_path_and_a_standard_width():
    url = wiki.commons_thumb("Acropolis of Athens 01361.JPG")

    assert url == (
        "https://upload.wikimedia.org/wikipedia/commons/thumb/3/37/"
        "Acropolis_of_Athens_01361.JPG/500px-Acropolis_of_Athens_01361.JPG"
    )


def test_the_place_page_shows_the_photo_description_and_listen_button(owner_client, museum):
    with patch("apps.places.wiki._get_json", side_effect=fake_wikimedia):
        content = owner_client.get(reverse("places:detail", args=[museum.pk])).content.decode()

    assert 'src="https://upload.wikimedia.org/wikipedia/commons/thumb/' in content
    assert "Photo: Wikimedia Commons" in content
    assert "A museum about Portuguese navigation." in content
    assert 'data-listen="place-description"' in content
    assert 'data-listen-lang="en"' in content
    assert "Read more on Wikipedia" in content


def test_photos_are_allowed_only_from_wikimedia_and_the_maps(client, db):
    policy = client.get(reverse("accounts:login"))["Content-Security-Policy"]
    rules = dict(rule.strip().split(" ", 1) for rule in policy.split(";"))

    assert set(rules["img-src"].split()) == {
        "'self'",
        "data:",
        "blob:",
        "https://upload.wikimedia.org",
        "https://thumb.wikimedia.org",
        "https://tile.openstreetmap.org",
        "https://tiles.openfreemap.org",
    }
    assert rules["connect-src"] == (
        "'self' https://tiles.openfreemap.org https://api.open-meteo.com"
        " https://geocoding-api.open-meteo.com"
    )
    assert rules["worker-src"] == "'self'"
    assert rules["script-src"] == "'self'"


def test_the_list_shows_a_photo_or_a_category_icon(owner_client, museum, user):
    museum.place.image_url = "https://upload.wikimedia.org/x/250px-y.jpg"
    museum.place.save()
    services.add_own_place(
        user, name="Kafeneio", category="eat", locality="", country="", address="", note=""
    )

    content = owner_client.get(reverse("places:list")).content.decode()

    assert 'src="https://upload.wikimedia.org/x/250px-y.jpg"' in content
    assert "🍽️" in content


def test_the_fill_command_looks_up_saved_places_not_checked_yet(museum):
    with patch("apps.places.wiki._get_json", side_effect=fake_wikimedia):
        call_command("fill_place_details")

    assert Place.objects.get(pk=museum.place.pk).image_url


# Sights nearby


def geo_page(title, qid, lat, lon, description="Museum", thumb=True):
    page = {
        "title": title,
        "description": description,
        "coordinates": [{"lat": lat, "lon": lon}],
        "pageprops": {"wikibase_item": qid},
    }
    if thumb:
        page["thumbnail"] = {"source": f"https://upload.wikimedia.org/{qid}/250px-x.jpg"}
    return page


GREEK_PAGES = [
    geo_page("Μοναστήρι των Ιερονυμιτών", "Q1", 38.6979, -9.2061, "μονή"),
    geo_page("Παλάτι Μπελέμ", "Q2", 38.6965, -9.2001, "παλάτι"),
]
ENGLISH_PAGES = [
    geo_page("Jerónimos Monastery", "Q1", 38.6979, -9.2061),
    geo_page("National Coach Museum", "Q3", 38.6971, -9.1981),
    geo_page("Belém", "Q4", 38.6970, -9.2050, "Civil parish of Lisbon, municipality of Lisbon"),
    geo_page("Ajuda", "Q5", 38.71, -9.2, "Neighborhood"),
]


def fake_geo(lang, lat, lon):
    return GREEK_PAGES if lang == "el" else ENGLISH_PAGES


def test_sights_nearby_come_closest_first_in_my_language_first(user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with patch("apps.places.nearby._ask", side_effect=fake_geo):
        sights = nearby.around(saved.place, "el")

    assert [s.wikidata for s in sights] == ["Q1", "Q2", "Q3"]
    assert sights[0].title == "Μοναστήρι των Ιερονυμιτών"
    assert sights[2].lang == "en"
    assert sights[0].metres < sights[1].metres < sights[2].metres
    assert sights[0].url == "https://el.wikipedia.org/wiki/" + (
        "%CE%9C%CE%BF%CE%BD%CE%B1%CF%83%CF%84%CE%AE%CF%81%CE%B9_%CF%84%CF%89%CE%BD_"
        "%CE%99%CE%B5%CF%81%CE%BF%CE%BD%CF%85%CE%BC%CE%B9%CF%84%CF%8E%CE%BD"
    )


def test_areas_and_the_place_itself_are_left_out(user, museum):
    museum.place.wikidata = "Q3"
    museum.place.save()

    with patch("apps.places.nearby._ask", side_effect=fake_geo):
        sights = nearby.around(museum.place, "en")

    assert "Q3" not in [s.wikidata for s in sights]
    assert not {"Q4", "Q5"} & {s.wikidata for s in sights}


def test_places_without_a_pin_have_no_sights_nearby(user):
    kept = services.add_own_place(
        user, name="Kafeneio", category="eat", locality="", country="", address="", note=""
    )

    with patch("apps.places.nearby._ask") as ask:
        assert nearby.around(kept.place) == []

    ask.assert_not_called()


def test_the_nearby_list_loads_after_the_page(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    with patch("apps.places.wiki._get_json", return_value=None):
        page = owner_client.get(reverse("places:detail", args=[saved.pk])).content.decode()
    assert f'hx-get="{reverse("places:nearby", args=[saved.pk])}"' in page

    with patch("apps.places.nearby._ask", side_effect=fake_geo), translation.override("el"):
        content = owner_client.get(
            reverse("places:nearby", args=[saved.pk]), headers={"accept-language": "el"}
        ).content.decode()

    assert "Jerónimos Monastery" in content or "Μοναστήρι" in content
    assert "250px-x.jpg" in content


def test_saving_a_sight_from_nearby(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with patch("apps.places.nearby._ask", side_effect=fake_geo):
        response = owner_client.post(
            reverse("places:nearby_save", args=[saved.pk]), {"wikidata": "Q3"}
        )

    sight = SavedPlace.objects.get(place__wikidata="Q3")
    assert response["Location"] == reverse("places:detail", args=[sight.pk])
    assert sight.place.source == Place.Source.WIKIPEDIA
    assert sight.place.wikipedia == "en:National Coach Museum"
    assert sight.place.locality == "Lisboa"


def test_a_sight_the_app_knows_from_the_map_is_reused(owner_client, user, museum):
    museum.place.wikidata = "Q3"
    museum.place.save()
    services.remove(user, museum, version=museum.version)
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with patch("apps.places.nearby._ask", side_effect=fake_geo):
        owner_client.post(reverse("places:nearby_save", args=[saved.pk]), {"wikidata": "Q3"})

    assert SavedPlace.objects.get(place__wikidata="Q3").place == museum.place


def test_saving_a_sight_that_is_not_shown_is_refused(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with patch("apps.places.nearby._ask", side_effect=fake_geo):
        owner_client.post(reverse("places:nearby_save", args=[saved.pk]), {"wikidata": "Q999"})

    assert not SavedPlace.objects.filter(place__wikidata="Q999").exists()


def test_wikipedia_being_down_is_explained(owner_client, user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))

    with patch("apps.places.nearby._ask", side_effect=nearby.Unavailable("down")):
        content = owner_client.get(reverse("places:nearby", args=[saved.pk])).content.decode()

    assert "Wikipedia couldn" in content


# Filtering by city


def test_places_can_be_filtered_by_city(owner_client, user):
    services.save_from_osm(user, found(PASTEIS))
    services.add_own_place(
        user, name="Ακρόπολη", category="see", locality="Αθήνα", country="", address="", note=""
    )
    services.add_own_place(
        user, name="Pin", category="other", locality="", country="", address="", note=""
    )

    lisbon = owner_client.get(reverse("places:list"), {"city": "Lisboa"}).content.decode()
    nowhere = owner_client.get(reverse("places:list"), {"city": "-"}).content.decode()

    assert "Pastéis de Belém" in lisbon and "Ακρόπολη" not in lisbon
    assert "Pin" in nowhere and "Pastéis" not in nowhere
    assert 'class="app-link-row app-check-row is-on" href="?status=open&amp;city=Lisboa"' in lisbon


def test_an_unknown_city_shows_everything(owner_client, user):
    services.save_from_osm(user, found(PASTEIS))

    content = owner_client.get(reverse("places:list"), {"city": "Atlantis"}).content.decode()

    assert "Pastéis de Belém" in content


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Παρθενώνας", "αρχαίος ναός", True),
        ("National Coach Museum", "Museum in Lisbon, Portugal", True),
        ("Πινακοθήκη Μοντέρνας Τέχνης Τέιτ", "", True),
        ("Statue of Queen Anne", "Statue in the City of London", True),
        ("Μείζον Λονδίνο", "διοικητική περιφέρεια της Αγγλίας", False),
        ("Σίτι του Λονδίνου", "περιοχή που αποτελεί το ιστορικό κέντρο", False),
        ("St Paul's tube station", "London Underground station", False),
        ("Casa Pia", "Portuguese educational institution", False),
        ("Diocese of London", "Diocese of the Church of England", False),
    ],
)
def test_only_things_to_see_count_as_sights(title, description, expected):
    assert nearby.is_sight(title, description) is expected


def test_major_sights_come_before_closer_small_ones(user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    pages = [
        {**geo_page("Small statue", "Q10", 38.6976, -9.2033, "Statue"), "length": 900},
        {**geo_page("Big museum", "Q11", 38.6990, -9.2100, "Museum"), "length": 40000},
    ]

    with patch("apps.places.nearby._ask", return_value=pages):
        sights = nearby.around(saved.place, "en")

    assert [s.title for s in sights] == ["Big museum", "Small statue"]
