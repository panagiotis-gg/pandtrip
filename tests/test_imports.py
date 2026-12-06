from datetime import time
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import translation

from apps.imports import matching, services
from apps.imports.models import ImportBatch, ImportRow
from apps.places import osm
from apps.places import services as place_services
from apps.places.models import Place, SavedPlace

from .places_data import MUSEUM, PASTEIS, found
from .takeout_data import LIST_CSV, takeout_zip

pytestmark = pytest.mark.django_db

PASTEIS_FOUND = found(PASTEIS)
MUSEUM_FOUND = found(MUSEUM)
OTHER_CAFE = found({**PASTEIS, "osm_id": 99, "name": "Pastelaria Lisboa", "namedetails": {}})


def start(user, data=None, name="takeout.zip", city="Lisboa", ready=True):
    batch = services.start_import(
        user, file_name=name, data=data or takeout_zip(), city_hint=city, language="en"
    )
    if ready:
        # As if the person accepted the cities suggested for each list.
        services.confirm_lists(batch, batch.list_cities)
    return batch


def fake_map(query, *, near="", language="en", around=None):
    """A tiny map: what OpenStreetMap might answer for each name in the test export."""
    answers = {
        "Pastéis de Belém": [PASTEIS_FOUND, OTHER_CAFE],
        "Time Out Market": [OTHER_CAFE],
        "Museu de Marinha": [MUSEUM_FOUND],
    }
    return answers.get(query, [])


# Matching rules


def test_one_result_with_the_same_name_is_a_confident_match():
    decision = matching.decide("Pasteis de Belem", None, None, [PASTEIS_FOUND, OTHER_CAFE])

    assert decision.match == "confirmed"
    assert decision.chosen == PASTEIS_FOUND


def test_a_name_in_another_alphabet_still_matches():
    decision = matching.decide("Πατίσερι του Μπελέμ", None, None, [PASTEIS_FOUND])

    assert decision.match == "confirmed"


def test_two_places_with_the_same_name_need_a_choice():
    twin = found({**PASTEIS, "osm_id": 2, "lat": "38.70", "lon": "-9.10"})

    decision = matching.decide("Pastéis de Belém", None, None, [PASTEIS_FOUND, twin])

    assert decision.match == "uncertain"
    assert set(decision.candidates) == {PASTEIS_FOUND, twin}


def test_a_known_spot_confirms_a_similar_name_close_by():
    decision = matching.decide("Museu da Marinha", 38.6917, -9.2161, [MUSEUM_FOUND])

    assert decision.match == "confirmed"


def test_the_right_name_far_from_the_saved_spot_needs_a_choice():
    decision = matching.decide("Museu de Marinha", 41.15, -8.61, [MUSEUM_FOUND])

    assert decision.match == "uncertain"


def test_nothing_alike_on_the_map_keeps_the_entry_as_saved():
    assert matching.decide("Grandma's kitchen", None, None, [MUSEUM_FOUND]).match == "unmatched"
    assert matching.decide("Anything", None, None, []).match == "unmatched"


def test_distance_is_measured_in_metres():
    assert matching.distance_metres(38.6916, -9.2160, 38.6916, -9.2160) == 0
    assert 100 < matching.distance_metres(38.6916, -9.2160, 38.6925, -9.2160) < 110


# Importing


def test_starting_an_import_reads_every_row_and_waits_to_match(user):
    batch = start(user)

    assert batch.rows.count() == 6
    assert set(batch.rows.values_list("state", flat=True)) == {"pending"}
    assert batch.unreadable == 2


def test_the_same_file_twice_points_to_the_first_import(user):
    complete = LIST_CSV.replace(",Just a note,,,\n", "").encode()
    first = start(user, data=complete, name="list.csv")

    with pytest.raises(services.AlreadyImported) as raised:
        start(user, data=complete, name="list.csv")

    assert raised.value.batch == first


def test_a_file_only_partly_read_before_can_be_imported_again(user):
    first = start(user)  # two of its rows couldn't be read
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        services.process_some(first, seconds=60, limit=100)

    again = start(user)

    assert again != first
    assert again.rows.filter(state="duplicate").count() == 6
    assert again.rows.filter(state="pending").count() == 0


def test_a_file_that_is_not_takeout_explains_itself(user):
    with translation.override("en"), pytest.raises(services.ImportFailed, match="Takeout zip"):
        start(user, data=b"hello", name="notes.txt")


def test_matching_adds_confident_matches_and_keeps_unmatched_ones(user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        assert services.process_some(batch, seconds=60, limit=100)

    states = dict(batch.rows.values_list("name", "state"))
    assert states["Pastéis de Belém"] == "added"
    assert states["Museu de Marinha"] == "added"
    assert states["Time Out Market"] == "added"  # nothing alike on the map: kept as saved
    assert states[""] == "added"  # the dropped pin
    assert services.summary(batch)["pending"] == 0

    pasteis = SavedPlace.objects.get(place__osm_id=1234567)
    assert pasteis.note == "Custard tarts"
    assert pasteis.tags == ["Lisbon food"]
    assert pasteis.place.google_maps_url.startswith("https://www.google.com/maps/place/")
    market = SavedPlace.objects.get(place__name="Time Out Market")
    assert market.place.source == Place.Source.GOOGLE
    assert market.status == SavedPlace.Status.WANT


def test_matching_searches_near_the_pin_or_in_the_chosen_city(user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=fake_map) as search:
        services.process_some(batch, seconds=60, limit=100)

    calls = {call.args[0]: call.kwargs for call in search.call_args_list}
    assert calls["Pastéis de Belém"]["near"] == "Lisboa"
    assert calls["Museu de Marinha"]["around"] == (38.6916, -9.2160)
    # A dropped pin has no name to search by.
    assert "" not in calls


def test_matching_stops_politely_when_the_map_is_unavailable(user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=osm.SearchUnavailable):
        assert services.process_some(batch, seconds=60, limit=100) is False

    assert batch.rows.filter(state="pending").count() == 6


def test_matching_works_in_small_steps(user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        services.process_some(batch, seconds=60, limit=2)

    assert batch.rows.filter(state="pending").count() == 4


def unsure_row(user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv")
    twin = found({**PASTEIS, "osm_id": 2, "lat": "38.70", "lon": "-9.10"})
    with patch("apps.imports.services.osm.search", return_value=[PASTEIS_FOUND, twin]):
        services.process_some(batch, seconds=60, limit=1)
    return batch.rows.get(position=0)


def test_an_unsure_match_waits_with_its_candidates(user):
    row = unsure_row(user)

    assert row.state == ImportRow.State.REVIEW
    assert [c["osm_id"] for c in row.candidates] == [1234567, 2]
    assert not SavedPlace.objects.exists()


def test_choosing_a_candidate_saves_that_place(user):
    row = services.resolve(unsure_row(user), choice="1")

    assert row.state == "added"
    assert row.saved_place.place.osm_id == 2


def test_keeping_an_unsure_entry_saves_it_as_it_was_in_google(user):
    row = services.resolve(unsure_row(user), choice="keep")

    assert row.saved_place.place.source == Place.Source.GOOGLE


def test_skipping_an_unsure_entry_saves_nothing(user):
    row = services.resolve(unsure_row(user), choice="skip")

    assert row.state == "skipped"
    assert not SavedPlace.objects.exists()


def test_an_answer_can_only_be_given_once(user):
    row = services.resolve(unsure_row(user), choice="skip")

    with pytest.raises(services.ImportFailed):
        services.resolve(row, choice="0")


def test_a_made_up_choice_is_refused(user):
    with pytest.raises(services.ImportFailed):
        services.resolve(unsure_row(user), choice="7")


def test_a_new_export_skips_places_imported_before(user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        services.process_some(batch, seconds=60, limit=100)

    newer = start(user, data=takeout_zip({"Takeout/Saved/New.csv": b"Title,URL\nNew spot,\n"}))

    assert newer.rows.filter(state="pending").count() == 1
    assert newer.rows.filter(state="duplicate").count() == 6


def test_a_place_already_saved_by_hand_is_not_saved_twice(user):
    place_services.save_from_osm(user, PASTEIS_FOUND)
    batch = start(user, data=LIST_CSV.encode(), name="list.csv")
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        services.process_some(batch, seconds=60, limit=100)

    assert batch.rows.get(position=0).state == "duplicate"
    assert SavedPlace.objects.filter(place__osm_id=1234567).count() == 1


# Screens


def test_uploading_starts_an_import_and_shows_its_page(owner_client, user):
    upload = SimpleUploadedFile("takeout.zip", takeout_zip(), content_type="application/zip")

    response = owner_client.post(reverse("imports:upload"), {"file": upload, "city_hint": "Lisboa"})

    batch = ImportBatch.objects.get(user=user)
    assert response["Location"] == reverse("imports:batch", args=[batch.pk])
    assert batch.city_hint == "Lisboa"


def test_uploading_something_else_shows_why(owner_client):
    upload = SimpleUploadedFile("photo.jpg", b"...", content_type="image/jpeg")

    response = owner_client.post(reverse("imports:upload"), {"file": upload})

    assert "Upload the Takeout zip" in response.content.decode()
    assert not ImportBatch.objects.exists()


def test_the_import_page_keeps_matching_while_open(owner_client, user):
    batch = start(user)
    content = owner_client.get(reverse("imports:batch", args=[batch.pk])).content.decode()

    assert f'hx-post="{reverse("imports:step", args=[batch.pk])}"' in content
    assert "0 of 6" in content


def test_each_step_reports_progress_and_reloads_when_done(owner_client, user):
    batch = start(user)
    url = reverse("imports:step", args=[batch.pk])
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        with patch.object(services, "STEP_ROWS", 4):
            first = owner_client.post(url, headers={"HX-Request": "true"})
        last = owner_client.post(url, headers={"HX-Request": "true"})

    assert "4 of 6" in first.content.decode()
    assert "HX-Refresh" not in first
    assert last["HX-Refresh"] == "true"


def test_without_scripts_the_continue_button_still_works(owner_client, user):
    batch = start(user)
    with patch("apps.imports.services.osm.search", side_effect=fake_map):
        response = owner_client.post(reverse("imports:step", args=[batch.pk]))

    assert response["Location"] == reverse("imports:batch", args=[batch.pk])


def test_unsure_entries_are_listed_and_answered(owner_client, user):
    row = unsure_row(user)
    page = owner_client.get(reverse("imports:batch", args=[row.batch_id])).content.decode()
    assert "Which place did you mean?" in page

    owner_client.post(reverse("imports:resolve", args=[row.batch_id, row.pk]), {"choice": "0"})

    row.refresh_from_db()
    assert row.state == "added"


def test_someone_else_s_import_looks_like_it_does_not_exist(client, other_user, user):
    batch = start(user)
    client.force_login(other_user)

    assert client.get(reverse("imports:batch", args=[batch.pk])).status_code == 404
    assert client.post(reverse("imports:step", args=[batch.pk])).status_code == 404


def test_imported_places_open_their_google_maps_link(owner_client, user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv")
    with patch("apps.imports.services.osm.search", return_value=[]):
        services.process_some(batch, seconds=60, limit=100)
    saved = SavedPlace.objects.get(place__name="Time Out Market")

    content = owner_client.get(reverse("places:detail", args=[saved.pk])).content.decode()

    assert "https://www.google.com/maps/place/Time+Out+Market/" in content


# Cities per list

LONDON_CSV = b"Title,URL\nTate,\n"


def test_each_list_gets_the_city_its_name_mentions_or_the_one_given(user):
    data = takeout_zip({"Takeout/Saved/Activities in London.csv": LONDON_CSV})

    batch = start(user, data=data, ready=False)

    assert batch.list_cities == {
        "Activities in London": "London",
        "Lisbon food": "Lisboa",
        "Saved Places": "Lisboa",
    }
    assert not batch.lists_ready


def test_matching_waits_until_the_lists_are_confirmed(user):
    batch = start(user, ready=False)
    with patch("apps.imports.services.osm.search", side_effect=fake_map) as search:
        services.process_some(batch, seconds=60, limit=100)

    search.assert_not_called()
    assert batch.rows.filter(state="pending").count() == 6


def test_each_list_is_searched_in_its_own_city(user):
    data = takeout_zip({"Takeout/Saved/Activities in London.csv": LONDON_CSV})
    batch = start(user, data=data, ready=False)
    services.confirm_lists(batch, {**batch.list_cities, "Lisbon food": "Lisboa centro"})

    with patch("apps.imports.services.osm.search", side_effect=fake_map) as search:
        services.process_some(batch, seconds=60, limit=100)

    calls = {call.args[0]: call.kwargs["near"] for call in search.call_args_list}
    assert calls["Tate"] == "London"
    assert calls["Pastéis de Belém"] == "Lisboa centro"


def test_the_list_step_is_shown_before_matching(owner_client, user):
    batch = start(user, ready=False)
    url = reverse("imports:batch", args=[batch.pk])

    content = owner_client.get(url).content.decode()
    assert "Where are these lists?" in content
    assert "hx-post" not in content

    owner_client.post(reverse("imports:confirm_lists", args=[batch.pk]), {"city-0": "Porto"})
    batch.refresh_from_db()
    assert batch.lists_ready
    assert "Porto" in batch.list_cities.values()


def run_all(batch, answers=fake_map):
    with patch("apps.imports.services.osm.search", side_effect=answers):
        services.process_some(batch, seconds=60, limit=100)


def test_searching_a_list_again_upgrades_places_kept_from_google(user, trip):
    from apps.trips import itinerary

    batch = start(user, data=LIST_CSV.encode(), name="list.csv", city="")
    run_all(batch, answers=lambda *a, **k: [])  # nothing found anywhere the first time
    kept = SavedPlace.objects.get(place__name="Pastéis de Belém")
    assert kept.place.source == Place.Source.GOOGLE
    from apps.places import services as place_services

    place_services.set_note(user, kept, version=kept.version, note="Go early")
    kept.refresh_from_db()
    stop = itinerary.add_item(
        user, trip, date=trip.stops.get().starts_on, starts_at=time(10), ends_at=time(11),
        saved_place=kept,
    )  # fmt: skip

    count = services.rematch_list(batch, list_name="list", city="Lisboa")
    run_all(batch)

    assert count == 2  # the two named entries; the dropped pin has no name to search
    kept.refresh_from_db()
    assert kept.place.osm_id == 1234567
    assert (kept.note, kept.status) == ("Go early", "scheduled")
    stop.refresh_from_db()
    assert stop.place == kept.place
    assert not Place.objects.filter(source=Place.Source.GOOGLE, name="Pastéis de Belém").exists()


def test_searching_again_merges_with_a_place_already_saved(user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv", city="")
    run_all(batch, answers=lambda *a, **k: [])
    place_services.save_from_osm(user, PASTEIS_FOUND)

    services.rematch_list(batch, list_name="list", city="Lisboa")
    run_all(batch)

    assert SavedPlace.objects.filter(place__osm_id=1234567).count() == 1
    assert not SavedPlace.objects.filter(
        place__name="Pastéis de Belém", place__source="google"
    ).exists()


def test_unsure_entries_kept_before_offer_no_skip(owner_client, user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv", city="")
    run_all(batch, answers=lambda *a, **k: [])
    twin = found({**PASTEIS, "osm_id": 2, "lat": "38.70", "lon": "-9.10"})
    services.rematch_list(batch, list_name="list", city="Lisboa")
    run_all(batch, answers=lambda *a, **k: [PASTEIS_FOUND, twin])
    row = batch.rows.get(state="review", name="Pastéis de Belém")

    content = owner_client.get(reverse("imports:batch", args=[batch.pk])).content.decode()
    assert 'value="skip"' not in content

    services.resolve(row, choice="skip")
    assert SavedPlace.objects.filter(place__name="Pastéis de Belém").exists()


def test_searching_again_needs_a_list_from_this_import(user):
    batch = start(user)

    with pytest.raises(services.ImportFailed):
        services.rematch_list(batch, list_name="Someone else's list", city="Rome")


def test_the_lists_section_offers_to_search_again(owner_client, user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv", city="")
    run_all(batch, answers=lambda *a, **k: [])

    content = owner_client.get(reverse("imports:batch", args=[batch.pk])).content.decode()

    assert "Search again" in content
    owner_client.post(
        reverse("imports:rematch_list", args=[batch.pk]), {"list_name": "list", "city": "Lisboa"}
    )
    assert batch.rows.filter(state="pending").count() == 2


def test_an_import_from_before_cities_per_list_can_search_again(user):
    batch = start(user, data=LIST_CSV.encode(), name="list.csv", city="")
    run_all(batch, answers=lambda *a, **k: [])
    batch.list_cities = {}
    batch.save()

    assert services.rematch_list(batch, list_name="list", city="Lisboa") == 2


def test_an_oversized_upload_is_refused_before_it_is_read(owner_client):
    with patch("apps.imports.views.UploadForm") as form:
        response = owner_client.post(
            reverse("imports:upload"),
            data=b"x",
            content_type="application/zip",
            CONTENT_LENGTH=str(30 * 1024 * 1024),
        )

    form.assert_not_called()
    assert response["Location"] == reverse("imports:upload")
