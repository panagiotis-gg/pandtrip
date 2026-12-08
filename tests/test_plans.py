"""Suggested plans for a city: ideas from Wikivoyage, chosen by an AI or by rules, reviewed and
changed freely, and only added to the trip when confirmed."""

import json
from datetime import date, time
from unittest.mock import patch

import pytest
from django.urls import reverse

from apps.places.models import Place, SavedPlace
from apps.plans import ai, builder, services, wikivoyage
from apps.plans.models import PlanDraft, PlanItem
from apps.trips import itinerary
from apps.trips.models import ItineraryItem, TripMember

from .conftest import make_user

pytestmark = pytest.mark.django_db

WIKITEXT = """
==See==
* {{see
| name=Castle | lat=38.7139 | long=-9.1334 | wikidata=Q1
| content=The city's '''castle''', with [[views|great views]].
}}
* {{see | name=Cathedral | lat=38.7098 | long=-9.1335 | content=Old cathedral.}}
* {{see | name=Tile Museum | lat=38.7247 | long=-9.1138 | hours=Tu-Su 10:00-18:00 | content=Tiles.}}
* {{see | name=Garden | lat=38.7166 | long=-9.1489 | content=A park.}}
* {{see | name=No position | content=Skipped.}}
==Eat==
===Budget===
* {{eat | name=Tasca | lat=38.7120 | long=-9.1300 | price=10 € | content=Where locals eat.}}
* {{eat | name=Snack Bar | lat=38.7110 | long=-9.1320 | content=Cheap and typical.}}
===Splurge===
* {{eat | name=Fancy | lat=38.7100 | long=-9.1400 | content=Tasting menu.}}
* {{eat | name=Bistro | lat=38.7150 | long=-9.1350 | content=Home-made food.}}
==Drink==
* {{drink | name=Wine Bar | lat=38.7130 | long=-9.1340 | content=Local wines.}}
* {{drink | name=Beer Hall | lat=38.7140 | long=-9.1360 | content=Craft beer.}}
"""


@pytest.fixture
def listings():
    return wikivoyage.parse(WIKITEXT, district="Centre")


@pytest.fixture
def stop(trip):
    stop = trip.stops.get()
    stop.stay_lat, stop.stay_lon = 38.7139, -9.1394
    stop.save()
    return stop


@pytest.fixture(autouse=True)
def guide(listings):
    with (
        patch("apps.plans.wikivoyage.city_title", return_value="Lisbon"),
        patch("apps.plans.wikivoyage.listings", return_value=listings),
        patch("apps.plans.wikivoyage.wikidata_by_name", return_value={}),
        patch("apps.plans.wikivoyage.fame", return_value={"Q1": 60}),
        patch("apps.plans.ai.enabled", return_value=False),
    ):
        yield


def test_listings_are_read_from_the_guide(listings):
    names = [listing.name for listing in listings]
    assert "No position" not in names
    castle = listings[0]
    assert castle.content == "The city's castle, with great views."
    assert castle.wikidata == "Q1"
    tasca = next(listing for listing in listings if listing.name == "Tasca")
    assert (tasca.kind, tasca.tier, tasca.price, tasca.district) == (
        "eat",
        "budget",
        "10 €",
        "Centre",
    )


def test_a_plan_doesnt_change_the_trip_until_confirmed(user, stop):
    draft = builder.build(user, stop, pace="relaxed")

    assert draft.items.filter(date__isnull=False).exists()
    assert not ItineraryItem.objects.exists()
    assert not SavedPlace.objects.exists()


def test_each_day_gets_sights_and_meals_in_order(user, stop):
    draft = builder.build(user, stop, pace="relaxed")

    first = list(draft.items.filter(date=stop.starts_on).order_by("starts_at"))
    slots = [item.slot for item in first]
    assert slots.count("sight") >= 1
    assert slots.index("lunch") < slots.index("dinner") < slots.index("drink")
    assert first[0].name == "Castle"
    assert all(a.ends_at <= b.starts_at for a, b in zip(first, first[1:], strict=False))


def test_times_avoid_what_is_already_planned(user, stop, trip):
    itinerary.add_item(
        user, trip, date=stop.starts_on, starts_at=time(9, 30), ends_at=time(12, 0), title="Tour"
    )

    draft = builder.build(user, stop, pace="relaxed")

    for item in draft.items.filter(date=stop.starts_on):
        assert item.ends_at <= time(9, 30) or item.starts_at >= time(12, 0)


def test_the_ai_chooses_and_explains(user, stop):
    def answer(_system, prompt):
        assert "Castle" in prompt and "Greek" in prompt
        ideas = json.loads(prompt.split("Ideas:\n", 1)[1].split("\n\n", 1)[0])
        number = {idea["name"]: idea["id"] for idea in ideas}
        return {
            "days": [
                {
                    "date": stop.starts_on.isoformat(),
                    "items": [
                        {"id": number["Tile Museum"], "slot": "sight", "why": "Πλακάκια."},
                        {"id": number["Tasca"], "slot": "lunch", "why": "Εκεί τρώνε οι ντόπιοι."},
                        {"id": 99, "slot": "sight", "why": "Doesn't exist."},
                        {"id": number["Tasca"], "slot": "dinner", "why": "Twice."},
                        {"id": number["Castle"], "slot": "drink", "why": "A sight isn't a bar."},
                        {"id": number["Wine Bar"], "slot": "lunch", "why": "A bar isn't lunch."},
                    ],
                }
            ],
            "tips": ["Πολλά κλείνουν τη Δευτέρα."],
        }

    with (
        patch("apps.plans.ai.enabled", return_value=True),
        patch("apps.plans.ai.ask_json", side_effect=answer),
        patch("django.utils.translation.get_language", return_value="el"),
    ):
        draft = builder.build(user, stop, pace="relaxed")

    planned = list(draft.items.filter(date__isnull=False).order_by("starts_at"))
    assert draft.by_ai
    assert draft.tips == ["Πολλά κλείνουν τη Δευτέρα."]
    assert [(item.name, item.slot) for item in planned] == [
        ("Tile Museum", "sight"),
        ("Tasca", "lunch"),
    ]
    assert planned[1].why == "Εκεί τρώνε οι ντόπιοι."


def test_without_the_ai_the_rules_still_plan(user, stop):
    with (
        patch("apps.plans.ai.enabled", return_value=True),
        patch("apps.plans.ai.ask_json", side_effect=ai.Unavailable("down")),
    ):
        draft = builder.build(user, stop, pace="relaxed")

    assert not draft.by_ai
    assert draft.items.filter(date__isnull=False).exists()


def test_saved_places_in_the_city_come_first(user, stop):
    place = Place.objects.create(
        name="Their café", category="eat", lat=38.713, lon=-9.135, locality="Lisbon", source="own"
    )
    mine = SavedPlace.objects.create(user=user, place=place, category="see")

    draft = builder.build(user, stop, pace="relaxed")

    assert draft.items.get(saved_place=mine).date == stop.starts_on


def test_without_a_spot_in_the_city_there_is_nothing_to_suggest(owner_client, trip):
    stop = trip.stops.get()

    response = owner_client.post(reverse("plans:start", args=[trip.pk, stop.pk]), follow=True)

    assert not PlanDraft.objects.exists()
    assert "Add where you stay" in response.content.decode()


def test_editing_moves_swaps_and_retimes(user, stop):
    draft = builder.build(user, stop, pace="relaxed")
    first_day, second_day = stop.starts_on, date.fromordinal(stop.starts_on.toordinal() + 1)
    sight = draft.items.filter(date=first_day, slot="sight").first()

    services.place_on(user, sight, day=second_day)
    sight.refresh_from_db()
    assert sight.date == second_day

    services.set_time(user, sight, starts_at=time(16, 0), ends_at=time(17, 0))
    sight.refresh_from_db()
    assert (sight.starts_at, sight.time_fixed) == (time(16, 0), True)
    for other in draft.items.filter(date=second_day).exclude(pk=sight.pk):
        assert other.ends_at <= time(16, 0) or other.starts_at >= time(17, 0)

    spare = draft.items.filter(slot="sight", date__isnull=False).exclude(pk=sight.pk).first()
    services.remove(user, spare)
    replacement = services.swap(user, sight)
    assert replacement.pk == spare.pk
    sight.refresh_from_db()
    assert sight.date is None and replacement.date == second_day

    services.remove(user, replacement)
    replacement.refresh_from_db()
    assert replacement.is_idea


def test_confirming_saves_the_places_and_plans_them(user, stop, trip):
    draft = builder.build(user, stop, pace="relaxed")
    planned = list(draft.items.filter(date__isnull=False))

    added = services.confirm(user, draft)

    assert added == len(planned)
    items = ItineraryItem.objects.filter(trip=trip)
    assert items.count() == len(planned)
    castle = items.get(place__name="Castle")
    source = planned[[item.name for item in planned].index("Castle")]
    assert (castle.date, castle.starts_at) == (source.date, source.starts_at)
    saved = castle.saved_place
    assert saved.user == user and saved.place.source == Place.Source.WIKIVOYAGE
    assert saved.place.locality == "Lisbon" and saved.place.wikidata == "Q1"
    draft.refresh_from_db()
    assert draft.status == PlanDraft.Status.CONFIRMED
    with pytest.raises(services.PlanError):
        services.confirm(user, draft)


def test_a_place_the_app_knows_is_reused(user, stop):
    known = Place.objects.create(name="Castelo", category="see", wikidata="Q1", source="osm")
    draft = builder.build(user, stop, pace="relaxed")

    services.confirm(user, draft)

    assert SavedPlace.objects.filter(user=user, place=known).exists()


def test_the_pages_work_and_confirming_goes_to_the_trip(owner_client, stop, trip):
    start = reverse("plans:start", args=[trip.pk, stop.pk])
    assert owner_client.get(start).status_code == 200

    response = owner_client.post(start, {"pace": "normal"})
    draft = PlanDraft.objects.get()
    assert response.url == reverse("plans:draft", args=[draft.pk])
    page = owner_client.get(response.url).content.decode()
    assert "Castle" in page and "Wikivoyage" in page

    response = owner_client.post(reverse("plans:confirm", args=[draft.pk]))
    assert response.url == reverse("trips:detail", args=[trip.pk])
    assert ItineraryItem.objects.exists()


def test_discarding_leaves_the_plan_alone(owner_client, user, stop, trip):
    draft = builder.build(user, stop, pace="relaxed")

    owner_client.post(reverse("plans:discard", args=[draft.pk]))

    assert not PlanDraft.objects.exists()
    assert not ItineraryItem.objects.exists()


def test_viewers_and_strangers_cant_plan(client, user, stop, trip):
    draft = builder.build(user, stop, pace="relaxed")
    viewer = make_user("Viewer")
    TripMember.objects.create(trip=trip, user=viewer, role=TripMember.Role.VIEWER)
    stranger = make_user("Stranger")

    for person in (viewer, stranger):
        client.force_login(person)
        assert client.get(reverse("plans:draft", args=[draft.pk])).status_code == 404
        assert client.post(reverse("plans:confirm", args=[draft.pk])).status_code == 404
        assert client.get(reverse("plans:start", args=[trip.pk, stop.pk])).status_code == 404
    assert PlanItem.objects.filter(draft=draft).exists()


def test_the_gap_between_stops_follows_the_distance():
    near = PlanItem(lat=38.7100, lon=-9.1300)
    close_by = PlanItem(lat=38.7110, lon=-9.1310)
    far = PlanItem(lat=38.7500, lon=-9.2000)

    assert builder.travel_minutes(near, close_by) == builder.GAP_MINUTES
    assert builder.travel_minutes(near, far) > builder.GAP_MINUTES
    assert builder.travel_minutes(near, far) % 5 == 0
