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
        patch("apps.plans.wikivoyage.title_by_name", return_value=""),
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


def saved(user, name, *, category="see", lat=38.713, lon=-9.135, must_see=False):
    place = Place.objects.create(
        name=name, category=category, lat=lat, lon=lon, locality="Lisbon", source="own"
    )
    return SavedPlace.objects.create(user=user, place=place, category=category, must_see=must_see)


def test_every_saved_place_goes_in_before_the_guide_s_ideas(user, stop):
    # Far from the guide's sights and from each other, they still all go in.
    far = [saved(user, f"Far {n}", lat=38.75 + n / 100, lon=-9.2) for n in range(4)]
    lunch = saved(user, "Our tasca", category="eat", lat=38.80, lon=-9.3)

    draft = builder.build(user, stop, pace="relaxed")

    for place in [*far, lunch]:
        assert draft.items.get(saved_place=place).date is not None
    # The free time has the guide's suggestions.
    assert draft.items.filter(date__isnull=False, saved_place__isnull=True, slot="sight").exists()


def test_saved_places_that_don_t_fit_are_shown_apart_and_can_be_swapped_in(
    owner_client, user, stop
):
    # Relaxed is 3 sights a day for 4 days: 14 can't all fit.
    places = [saved(user, f"Sight {n:02}", lat=38.71 + n / 1000) for n in range(14)]

    draft = builder.build(user, stop, pace="relaxed")

    left = draft.items.filter(date__isnull=True, saved_place__isnull=False)
    assert left.count() == 2
    assert set(
        draft.items.filter(saved_place__in=places).values_list("saved_place", flat=True)
    ) == {p.pk for p in places}
    page = owner_client.get(reverse("plans:draft", args=[draft.pk])).content.decode()
    assert "12 of your 14 saved places here are in the plan." in page
    assert "Not in the plan: 2 saved places" in page
    assert 'id="left-out"' in page

    idea = left.first()
    target = draft.items.filter(date=stop.starts_on, slot="sight").first()
    owner_client.post(reverse("plans:item_replace", args=[draft.pk, idea.pk]), {"with": target.pk})

    idea.refresh_from_db()
    target.refresh_from_db()
    assert idea.date == stop.starts_on and idea.starts_at is not None
    assert target.date is None
    # What was swapped out is now the one shown as left out.
    page = owner_client.get(reverse("plans:draft", args=[draft.pk])).content.decode()
    left_part = page.split('id="left-out"', 1)[1].split("More ideas", 1)[0]
    names = [part.split("</p>", 1)[0] for part in left_part.split('class="app-plan-name">')[1:]]
    assert target.name in names and idea.name not in names


def test_places_the_others_on_the_trip_share_go_in_too(user, other_user, stop, trip):
    TripMember.objects.create(trip=trip, user=other_user, role="editor")
    theirs = saved(other_user, "Their viewpoint")

    draft = builder.build(user, stop, pace="relaxed")

    assert draft.items.get(saved_place=theirs).date is not None


def test_without_a_guide_the_saved_places_still_make_a_plan(user, stop):
    mine = saved(user, "Only mine")

    with patch("apps.plans.wikivoyage.listings", return_value=[]):
        draft = builder.build(user, stop, pace="relaxed")

    assert draft.items.get(saved_place=mine).date == stop.starts_on


def test_a_saved_place_to_eat_goes_on_the_day_near_it(user, stop):
    for n in range(3):
        saved(user, f"West {n}", lat=38.69 + n / 1000, lon=-9.21)
    east = [saved(user, f"East {n}", lat=38.75 + n / 1000, lon=-9.10) for n in range(3)]
    tasca = saved(user, "Tasca by the east", category="eat", lat=38.752, lon=-9.101)

    draft = builder.build(user, stop, pace="relaxed")

    east_day = draft.items.get(saved_place=east[0]).date
    assert draft.items.get(saved_place=tasca).date == east_day


def test_a_day_already_full_gets_no_more_sights(user, stop, trip):
    for start, end in [(10, 12), (13, 15), (16, 19)]:
        itinerary.add_item(
            user, trip, date=stop.starts_on, starts_at=time(start), ends_at=time(end), title="Busy"
        )
    places = [saved(user, f"Sight {n}") for n in range(3)]

    draft = builder.build(user, stop, pace="relaxed")

    assert not draft.items.filter(date=stop.starts_on, slot="sight").exists()
    assert all(draft.items.get(saved_place=p).date != stop.starts_on for p in places)


def test_the_guide_is_found_by_the_city_s_name_when_the_area_has_none(user, stop):
    with (
        patch("apps.plans.wikivoyage.city_title", return_value=""),
        patch("apps.plans.wikivoyage.title_by_name", return_value="Lisbon") as by_name,
    ):
        draft = builder.build(user, stop, pace="relaxed")

    by_name.assert_called_once()
    assert draft.source_title == "Lisbon"


def test_no_second_lunch_when_the_day_already_has_one(user, stop, trip):
    itinerary.add_item(
        user, trip, date=stop.starts_on, starts_at=time(13), ends_at=time(14), title="Lunch booked"
    )

    draft = builder.build(user, stop, pace="relaxed")

    slots = list(draft.items.filter(date=stop.starts_on).values_list("slot", flat=True))
    assert "lunch" not in slots and "dinner" in slots


def test_what_is_already_booked_stays_at_its_time_and_isnt_suggested_again(
    owner_client, user, stop, trip
):
    castle = saved(user, "Castle", lat=38.7139, lon=-9.1334)
    booked = itinerary.add_item(
        user, trip, date=stop.starts_on, starts_at=time(15), ends_at=time(16), saved_place=castle
    )

    draft = builder.build(user, stop, pace="relaxed")

    # The guide's own "Castle" isn't suggested, since it's already booked.
    assert not draft.items.filter(name="Castle").exists()
    page = owner_client.get(reverse("plans:draft", args=[draft.pk])).content.decode()
    assert "Already in your plan · stays at this time" in page
    day = page.split(f'id="day-{stop.starts_on.isoformat()}"', 1)[1].split("</section>", 1)[0]
    assert "Castle" in day and "15:00" in day
    # Confirming leaves it as it was.
    services.confirm(user, draft)
    booked.refresh_from_db()
    assert (booked.starts_at, booked.ends_at) == (time(15), time(16))
    assert ItineraryItem.objects.filter(saved_place=castle).count() == 1


def test_the_places_list_is_by_city_then_category(owner_client, user):
    for name, city, category in [
        ("Porto café", "Porto", "eat"),
        ("Lisbon museum", "Lisbon", "museum"),
        ("Lisbon café", "Lisbon", "eat"),
    ]:
        place = Place.objects.create(
            name=name, category=category, lat=38.7, lon=-9.1, locality=city, source="own"
        )
        SavedPlace.objects.create(user=user, place=place, category=category)

    page = owner_client.get(reverse("places:list")).content.decode()

    def city(name):
        return page.index(f'app-city-section-name">{name}')

    assert city("Lisbon") < page.index("Lisbon café") < page.index("Lisbon museum") < city("Porto")
    assert city("Porto") < page.index("Porto café")
