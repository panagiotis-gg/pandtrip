from unittest.mock import patch

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import translation

from apps.changelog.models import ChangeLog
from apps.places import osm, selectors, services
from apps.places.models import Category, Place, SavedPlace

from .places_data import MUSEUM, PASTEIS, found

pytestmark = pytest.mark.django_db


@pytest.fixture
def pasteis(user):
    saved, _created = services.save_from_osm(user, found(PASTEIS))
    return saved


def own(user, name, **fields):
    defaults = {"category": Category.EAT, "locality": "", "country": "", "address": "", "note": ""}
    return services.add_own_place(user, name=name, **{**defaults, **fields})


# Saving


def test_saving_a_result_starts_it_as_want_to_visit(pasteis):
    assert pasteis.status == SavedPlace.Status.WANT
    assert pasteis.category == Category.EAT
    assert pasteis.place.opening_hours == "Mo-Su 08:00-23:00"
    assert ChangeLog.objects.filter(entity_type="places.savedplace", action="create").exists()


def test_saving_the_same_place_twice_keeps_one_entry(user, pasteis):
    again, created = services.save_from_osm(user, found(PASTEIS))

    assert not created
    assert again == pasteis
    assert SavedPlace.objects.count() == 1


def test_two_people_saving_a_place_share_it_but_keep_their_own_notes(user, other_user, pasteis):
    theirs, _created = services.save_from_osm(other_user, found(PASTEIS))

    assert theirs.place == pasteis.place
    assert Place.objects.count() == 1
    assert theirs != pasteis


def test_the_database_allows_one_place_per_map_object(pasteis):
    with pytest.raises(IntegrityError), transaction.atomic():
        Place.objects.create(
            name="Copy", category=Category.EAT, source="osm", osm_type="node", osm_id=1234567
        )


def test_a_place_added_by_hand_has_no_map_link(user):
    saved = own(user, "Grandma's taverna", locality="Nafplio", note="Ask for the stifado")

    assert saved.place.source == Place.Source.OWN
    assert not saved.place.has_location
    assert saved.note == "Ask for the stifado"


def test_place_names_show_in_the_user_s_language_when_the_map_has_it(pasteis):
    with translation.override("el"):
        assert pasteis.place.display_name == "Πατίσερι του Μπελέμ"
    with translation.override("en"):
        assert pasteis.place.display_name == "Pastéis de Belém"


def test_directions_use_coordinates_when_known(pasteis, user):
    assert "destination=38.6975%2C-9.2032" in pasteis.place.directions_url
    by_hand = own(user, "Kafeneio", locality="Nafplio")
    assert "destination=Kafeneio%2C+Nafplio" in by_hand.place.directions_url


# Changing


def test_status_changes_bump_the_version(user, pasteis):
    visited = services.set_status(user, pasteis, version=1, status="visited")

    assert (visited.status, visited.version) == ("visited", 2)


def test_scheduled_comes_from_the_itinerary_not_from_a_button(user, pasteis):
    with pytest.raises(services.PlaceError):
        services.set_status(user, pasteis, version=1, status="scheduled")


def test_a_stale_change_is_refused(user, pasteis):
    services.set_status(user, pasteis, version=1, status="visited")

    with pytest.raises(services.StaleEdit):
        services.set_status(user, pasteis, version=1, status="dismissed")


def test_someone_else_cannot_change_my_saved_place(other_user, pasteis):
    with pytest.raises(services.PlaceError):
        services.set_status(other_user, pasteis, version=1, status="dismissed")


def test_tags_are_trimmed_and_repeats_dropped(user, pasteis):
    saved = services.update_details(
        user,
        pasteis,
        version=1,
        category=Category.EAT,
        must_see=True,
        note=" Go early ",
        tags=" breakfast,  rainy   day, Breakfast ,,",
    )

    assert saved.tags == ["breakfast", "rainy day"]
    assert saved.note == "Go early"
    assert saved.must_see


def test_removing_keeps_the_shared_place_for_others(user, pasteis):
    services.remove(user, pasteis, version=1)

    assert not SavedPlace.objects.exists()
    assert Place.objects.count() == 1


# Finding my places


def test_search_ignores_alphabet_accents_and_case(user, pasteis):
    own(user, "Ακρόπολη", category=Category.SEE, locality="Αθήνα")

    def names(text):
        return [s.place.name for s in selectors.search_saved(user, text=text)]

    assert names("akropoli") == ["Ακρόπολη"]
    assert names("athina") == ["Ακρόπολη"]
    assert names("PASTEIS") == ["Pastéis de Belém"]
    assert names("lisboa") == ["Pastéis de Belém"]


def test_search_also_finds_tags(user, pasteis):
    services.update_details(
        user, pasteis, version=1, category="eat", must_see=False, note="", tags="πρωινό"
    )

    assert list(selectors.search_saved(user, text="proino")) == [pasteis]


def test_the_default_list_shows_places_still_to_visit(user, pasteis):
    visited = own(user, "Been there")
    services.set_status(user, visited, version=1, status="visited")
    dropped = own(user, "Not for us")
    services.set_status(user, dropped, version=1, status="dismissed")

    assert list(selectors.search_saved(user)) == [pasteis]
    assert list(selectors.search_saved(user, status="visited")) == [visited]
    assert selectors.counts_by_status(user) == {"open": 1, "visited": 1, "dismissed": 1, "all": 3}


def test_must_see_places_come_first(user, pasteis):
    later = own(user, "Later")
    services.update_details(
        user, pasteis, version=1, category="eat", must_see=True, note="", tags=""
    )

    assert list(selectors.search_saved(user)) == [pasteis, later]


def test_filtering_by_category(user, pasteis):
    museum, _created = services.save_from_osm(user, found(MUSEUM))

    assert list(selectors.search_saved(user, category=Category.MUSEUM)) == [museum]


# Screens


def test_places_screens_need_a_login(client):
    assert client.get(reverse("places:list"))["Location"].startswith(reverse("accounts:login"))


def test_the_list_shows_only_my_places(owner_client, other_user, pasteis):
    own(other_user, "Their secret spot")

    content = owner_client.get(reverse("places:list")).content.decode()

    assert "Pastéis de Belém" in content
    assert "Their secret spot" not in content


def test_someone_else_s_place_looks_like_it_does_not_exist(client, other_user, pasteis):
    client.force_login(other_user)

    assert client.get(reverse("places:detail", args=[pasteis.pk])).status_code == 404
    response = client.post(
        reverse("places:status", args=[pasteis.pk]), {"status": "visited", "version": 1}
    )
    assert response.status_code == 404


def test_searching_shows_results_with_attribution(owner_client):
    with patch("apps.places.views.osm.search", return_value=[found(PASTEIS)]) as search:
        response = owner_client.get(reverse("places:search"), {"q": "pasteis", "near": "Lisboa"})

    content = response.content.decode()
    assert "Pastéis de Belém" in content
    assert "OpenStreetMap contributors" in content
    assert search.call_args.kwargs == {"near": "Lisboa", "language": "en"}


def test_the_search_starts_in_the_next_trip_s_city(owner_client, trip):
    content = owner_client.get(reverse("places:search")).content.decode()

    assert 'value="Lisbon"' in content


def test_a_failed_search_suggests_adding_by_hand(owner_client):
    with patch("apps.places.views.osm.search", side_effect=osm.SearchUnavailable):
        response = owner_client.get(reverse("places:search"), {"q": "pasteis"})

    assert "add the place by hand" in response.content.decode()


def test_saving_a_result_uses_what_the_map_says_not_what_the_browser_sent(owner_client, user):
    with patch("apps.places.views.osm.search", return_value=[found(PASTEIS)]):
        response = owner_client.post(
            reverse("places:save"),
            {"q": "pasteis", "near": "", "osm_type": "node", "osm_id": "1234567",
             "name": "Something injected"},
        )  # fmt: skip

    saved = SavedPlace.objects.get(user=user)
    assert response["Location"] == reverse("places:detail", args=[saved.pk])
    assert saved.place.name == "Pastéis de Belém"


def test_saving_a_result_that_is_no_longer_there_explains(owner_client):
    with patch("apps.places.views.osm.search", return_value=[]):
        response = owner_client.post(
            reverse("places:save"),
            {"q": "pasteis", "osm_type": "node", "osm_id": "1"},
            follow=True,
        )

    assert "couldn&#x27;t be found again" in response.content.decode()
    assert not SavedPlace.objects.exists()


def test_already_saved_results_link_to_the_saved_place(owner_client, pasteis):
    with patch("apps.places.views.osm.search", return_value=[found(PASTEIS)]):
        content = owner_client.get(reverse("places:search"), {"q": "pasteis"}).content.decode()

    assert reverse("places:detail", args=[pasteis.pk]) in content


def test_adding_a_place_by_hand(owner_client, user):
    response = owner_client.post(
        reverse("places:add"),
        {"name": "Kafeneio", "category": "eat", "locality": "Nafplio", "country": "",
         "address": "", "note": ""},
    )  # fmt: skip

    saved = SavedPlace.objects.get(user=user)
    assert response["Location"] == reverse("places:detail", args=[saved.pk])


def test_marking_a_place_visited_from_its_page(owner_client, pasteis):
    owner_client.post(
        reverse("places:status", args=[pasteis.pk]), {"status": "visited", "version": 1}
    )

    pasteis.refresh_from_db()
    assert pasteis.status == "visited"


def test_editing_notes_and_tags_from_its_page(owner_client, pasteis):
    owner_client.post(
        reverse("places:detail", args=[pasteis.pk]),
        {"category": "eat", "must_see": "on", "tags": "sweet, breakfast", "note": "Custard tarts",
         "version": 1},
    )  # fmt: skip

    pasteis.refresh_from_db()
    assert (pasteis.must_see, pasteis.tags, pasteis.note) == (
        True,
        ["sweet", "breakfast"],
        "Custard tarts",
    )


def test_removing_asks_first(owner_client, pasteis):
    url = reverse("places:remove", args=[pasteis.pk])
    assert "Not going” instead" in owner_client.get(url).content.decode()

    owner_client.post(url, {"version": 1})

    assert not SavedPlace.objects.exists()


def test_the_place_page_offers_directions_in_google_maps(owner_client, pasteis):
    content = owner_client.get(reverse("places:detail", args=[pasteis.pk])).content.decode()

    assert "https://www.google.com/maps/dir/?api=1&amp;destination=38.6975%2C-9.2032" in content


def test_searches_are_limited_per_person(owner_client, settings):
    from django.core.cache import cache

    cache.clear()
    with patch("apps.places.views.osm.search", return_value=[]) as search:
        for _ in range(22):
            response = owner_client.get(reverse("places:search"), {"q": "museum"})

    assert search.call_count == 20
    assert "Too many searches" in response.content.decode()
    cache.clear()


def test_the_list_is_in_sections_by_category(owner_client, user):
    for name, category in [("Zoo cafe", "eat"), ("Castle", "see"), ("Art museum", "museum")]:
        services.add_own_place(
            user,
            name=name,
            category=category,
            locality="Lisbon",
            country="Portugal",
            address="",
            note="",
            lat=38.71,
            lon=-9.14,
        )

    page = owner_client.get(reverse("places:list")).content.decode()

    # Food first, then sights, then museums, whatever the names.
    def section(label):
        return page.index(f'app-place-section-name">{label}')

    assert section("Eat and drink") < page.index("Zoo cafe") < section("Sights")
    assert section("Sights") < page.index("Castle") < section("Museums")
    assert section("Museums") < page.index("Art museum")
