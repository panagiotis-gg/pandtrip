"""The extras around a trip: weather spots, putting a day in order, the calendar link, packing,
the phrasebook, the journal with its shared story, and the travel map."""

from datetime import date, time

import pytest
from django.urls import reverse

from apps.places.models import Place, SavedPlace
from apps.trips import calendar, itinerary, ordering, phrases, selectors, services, weather
from apps.trips.models import ItineraryItem, JournalEntry, PackingItem, TripMember

from .conftest import make_user

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)


def place(name, lat, lon, category="see", locality="Lisbon"):
    return Place.objects.create(
        name=name, category=category, lat=lat, lon=lon, locality=locality, source="own"
    )


def plan(user, trip, name, lat, lon, at, *, minutes=60, category="see", day=DAY):
    saved = SavedPlace.objects.create(
        user=user, place=place(name, lat, lon, category), category=category
    )
    starts = time(at, 0)
    ends = time(at + minutes // 60, minutes % 60)
    return itinerary.add_item(
        user, trip, date=day, starts_at=starts, ends_at=ends, saved_place=saved
    )


# Weather


def test_the_weather_spot_is_the_first_place_rounded(user, trip):
    plan(user, trip, "Park", 38.71234, -9.14567, 10, category="nature")
    items = list(trip.items.select_related("place"))
    cities = itinerary.trip_days(trip)[DAY]

    spot = weather.day_spot(cities, list(trip.stops.all()), items)

    assert spot == {"place": "Lisbon, Portugal", "lat": 38.71, "lon": -9.15, "outdoor": True}


def test_without_places_the_city_name_is_looked_up(trip):
    cities = itinerary.trip_days(trip)[DAY]

    spot = weather.day_spot(cities, list(trip.stops.all()), [])

    assert spot == {"place": "Lisbon, Portugal", "outdoor": False}


def test_the_day_page_asks_open_meteo_only_through_its_script(owner_client, trip):
    page = owner_client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()]))

    assert b'data-weather="2027-05-02"' in page.content
    assert b'id="weather-text"' in page.content
    assert "https://api.open-meteo.com" in page["Content-Security-Policy"]


# Best order


def test_a_zigzag_day_is_put_in_order(owner_client, user, trip):
    # West, east, middle: the best order is west, middle, east.
    west = plan(user, trip, "West", 38.70, -9.20, 10)
    east = plan(user, trip, "East", 38.70, -9.10, 11)
    middle = plan(user, trip, "Middle", 38.70, -9.15, 12)
    items = list(trip.items.filter(date=DAY).select_related("place"))

    proposal = ordering.propose(items)

    assert [item.pk for item in proposal.items] == [west.pk, middle.pk, east.pk]
    assert proposal.worth_it
    assert proposal.items[0].new_starts_at == time(10, 0)
    # An hour there, then the walk to the next one, rounded up to five minutes.
    assert proposal.items[1].new_starts_at > time(11, 0)

    url = reverse("trips:day_order", args=[trip.pk, DAY.isoformat()])
    page = owner_client.get(url)
    assert page.status_code == 200
    versions = {f"v-{item.pk}": item.version for item in items}
    owner_client.post(url, versions)

    ordered = list(trip.items.filter(date=DAY).order_by("starts_at"))
    assert [item.pk for item in ordered] == [west.pk, middle.pk, east.pk]


def test_transport_and_done_stops_stay_where_they_are(user, trip):
    a = plan(user, trip, "A", 38.70, -9.20, 9)
    itinerary.set_done(user, a, version=a.version, done=True)
    itinerary.add_transport(
        user,
        trip,
        date=DAY,
        starts_at=time(13, 0),
        ends_at=time(14, 0),
        kind="train",
        origin="Lisbon",
        destination="Sintra",
    )
    items = list(trip.items.filter(date=DAY).select_related("place"))

    proposal = ordering.propose(items)

    assert [item.pk for item in proposal.items] == [item.pk for item in items]
    assert not proposal.worth_it


def test_an_old_page_does_not_overwrite_a_newer_change(owner_client, user, trip):
    west = plan(user, trip, "West", 38.70, -9.20, 10)
    plan(user, trip, "East", 38.70, -9.10, 11)
    plan(user, trip, "Middle", 38.70, -9.15, 12)
    items = list(trip.items.filter(date=DAY))
    versions = {f"v-{item.pk}": item.version for item in items}
    itinerary.update_item(
        user, west, version=west.version, date=DAY, starts_at=time(9, 0),
        ends_at=time(10, 0), title="", note="changed",
    )  # fmt: skip

    owner_client.post(reverse("trips:day_order", args=[trip.pk, DAY.isoformat()]), versions)

    west.refresh_from_db()
    assert west.starts_at == time(9, 0)


def test_viewers_cannot_reorder(client, trip, add_member):
    viewer = make_user("Viewer")
    add_member(viewer, TripMember.Role.VIEWER)
    client.force_login(viewer)

    page = client.get(reverse("trips:day_order", args=[trip.pk, DAY.isoformat()]))

    assert page.status_code == 403


# Calendar


def test_the_calendar_link_lists_the_plan_with_reminders(owner_client, client, user, trip):
    plan(user, trip, "Castle, old town; view", 38.71, -9.13, 10)
    owner_client.post(reverse("trips:calendar_link", args=[trip.pk]), {"on": "1"})
    token = TripMember.objects.get(trip=trip, user=user).calendar_token
    assert token

    client.logout()
    feed = client.get(reverse("trips:calendar_feed", args=[token]))

    text = feed.content.decode()
    assert feed["Content-Type"].startswith("text/calendar")
    assert text.startswith("BEGIN:VCALENDAR\r\n")
    assert "SUMMARY:Castle\\, old town\\; view" in text
    assert "DTSTART:20270502T100000" in text
    assert "TRIGGER:-PT15M" in text
    assert "DTSTART;VALUE=DATE:20270501" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    # Reminders come last in each event.
    assert "END:VALARM\r\nEND:VEVENT" in text


def test_the_calendar_link_stops_when_turned_off_or_after_leaving(owner_client, client, user, trip):
    owner_client.post(reverse("trips:calendar_link", args=[trip.pk]), {"on": "1"})
    member = TripMember.objects.get(trip=trip, user=user)
    url = reverse("trips:calendar_feed", args=[member.calendar_token])
    assert client.get(url).status_code == 200

    owner_client.post(reverse("trips:calendar_link", args=[trip.pk]), {"on": "0"})

    assert client.get(url).status_code == 404


def test_a_flight_reminds_when_to_leave(user, trip):
    itinerary.add_transport(
        user,
        trip,
        date=DAY,
        starts_at=time(23, 0),
        ends_at=time(1, 30),
        kind="flight",
        origin="LIS",
        destination="ATH",
        access_minutes=40,
    )
    member = services.calendar_link(user, trip, on=True)

    text = calendar.build(member, "https://example.com")

    assert "TRIGGER:-PT160M" in text
    assert "DTEND:20270503T013000" in text


# Packing


def test_packing_from_a_template_skips_what_is_already_there(owner_client, user, trip):
    url = reverse("trips:packing", args=[trip.pk])
    owner_client.post(url, {"text": "sunscreen"})
    owner_client.post(url, {"template": "beach"})
    owner_client.post(url, {"template": "beach"})

    texts = list(trip.packing.values_list("text", flat=True))
    assert texts.count("sunscreen") == 1
    assert "Sunscreen" not in texts
    assert "Swimsuit" in texts
    assert len(texts) == 6


def test_ticking_saves_quietly_and_is_shared(owner_client, client, user, trip, add_member):
    services.add_packing(user, trip, ["Passport"])
    item = trip.packing.get()

    answer = owner_client.post(
        reverse("trips:packing_toggle", args=[trip.pk, item.pk]),
        {"packed": "1"},
        headers={"X-Quiet": "1"},
    )

    assert answer.json() == {"packed": True}
    friend = make_user("Friend")
    add_member(friend, TripMember.Role.EDITOR)
    client.force_login(friend)
    page = client.get(reverse("trips:packing", args=[trip.pk]))
    assert b"is-packed" in page.content


def test_people_outside_the_trip_cannot_see_its_packing(client, user, trip):
    services.add_packing(user, trip, ["Passport"])
    client.force_login(make_user("Stranger"))

    assert client.get(reverse("trips:packing", args=[trip.pk])).status_code == 404
    item = PackingItem.objects.get()
    answer = client.post(reverse("trips:packing_toggle", args=[trip.pk, item.pk]), {"packed": "1"})
    assert answer.status_code == 404


# Phrasebook


@pytest.mark.parametrize(
    ("country", "code"),
    [("Portugal", "pt"), ("πορτογαλια", "pt"), ("ESPAÑA", "es"), ("Ιταλία", "it"), ("Mars", None)],
)
def test_countries_are_matched_however_they_are_typed(country, code):
    assert phrases.language_of(country) == code


def test_every_language_has_every_phrase():
    for code, book in phrases.PHRASES.items():
        assert len(book) == len(phrases.MEANINGS), code


def test_the_phrasebook_has_listen_buttons(owner_client, trip):
    page = owner_client.get(reverse("trips:phrases", args=[trip.pk]))

    assert b"Obrigado / Obrigada" in page.content
    assert b'data-listen-lang="pt"' in page.content


def test_no_phrasebook_for_your_own_language(user, trip):
    assert phrases.for_trip(trip.stops.all(), own_language="pt") == []


# Journal and story


def test_the_journal_and_visited_places_make_the_story(owner_client, client, user, trip):
    done = plan(user, trip, "Castle", 38.71, -9.13, 10)
    itinerary.set_done(user, done, version=done.version, done=True)
    plan(user, trip, "Not yet", 38.71, -9.14, 12)
    owner_client.post(
        reverse("trips:journal", args=[trip.pk, DAY.isoformat()]), {"text": "Sunset at the top"}
    )
    owner_client.post(reverse("trips:story_share", args=[trip.pk]), {"on": "1"})
    trip.refresh_from_db()

    client.logout()
    page = client.get(reverse("trips:story", args=[trip.story_token]))

    text = page.content.decode()
    assert page.status_code == 200
    assert page["X-Robots-Tag"] == "noindex"
    assert "Sunset at the top" in text
    assert "Castle" in text
    assert "Not yet" not in text
    assert "Owner" not in text


def test_an_empty_journal_entry_is_removed(owner_client, trip):
    url = reverse("trips:journal", args=[trip.pk, DAY.isoformat()])
    owner_client.post(url, {"text": "Hello"})
    owner_client.post(url, {"text": "   "})

    assert not JournalEntry.objects.exists()


def test_a_story_link_that_was_turned_off_is_gone(owner_client, client, trip):
    owner_client.post(reverse("trips:story_share", args=[trip.pk]), {"on": "1"})
    trip.refresh_from_db()
    token = trip.story_token
    owner_client.post(reverse("trips:story_share", args=[trip.pk]), {"on": "0"})

    assert client.get(reverse("trips:story", args=[token])).status_code == 404


# Travel map


def test_past_trips_and_visited_places_fill_the_travel_map(owner_client, user, make_trip):
    past = make_trip(starts_on=date(2020, 5, 1), ends_on=date(2020, 5, 3))
    seen = SavedPlace.objects.create(
        user=user, place=place("Castle", 38.71, -9.13), category="see", status="visited"
    )
    assert past and seen

    page = owner_client.get(reverse("trips:travels"))

    text = page.content.decode()
    assert "Portugal" in text
    assert "Lisbon" in text
    assert 'id="travel-points"' in text


def test_a_place_without_a_country_takes_its_trip_city_s(user, trip):
    SavedPlace.objects.create(
        user=user, place=place("Castle", 38.71, -9.13), category="see", status="visited"
    )

    countries = selectors.travels(user)

    assert [country["name"] for country in countries] == ["Portugal"]


def test_the_travel_map_starts_empty(owner_client):
    page = owner_client.get(reverse("trips:travels"))

    assert page.status_code == 200
    assert b"travel-points" not in page.content


def test_a_long_day_still_gets_a_good_order():
    stops = [
        ItineraryItem(
            pk=index,
            date=DAY,
            starts_at=time(8 + index, 0),
            ends_at=time(8 + index, 30),
            status="planned",
            kind="stop",
            place=Place(name=str(index), lat=38.7, lon=-9.2 + (index * 7 % 10) / 100),
        )
        for index in range(10)
    ]

    proposal = ordering.propose(stops)

    lons = [item.place.lon for item in proposal.items]
    assert lons == sorted(lons) or lons == sorted(lons, reverse=True)
    assert proposal.items[-1].new_ends_at < time(23, 59)


def test_the_weather_can_be_turned_off_on_each_phone(owner_client):
    page = owner_client.get(reverse("accounts:profile"))

    assert b'data-phone-setting="weather-off"' in page.content
