"""Places the others on a trip saved in its cities show to everyone on it."""

from datetime import date, time

import pytest
from django.test import Client
from django.urls import reverse

from apps.places import services as place_services
from apps.places.models import SavedPlace
from apps.travel import snapshot
from apps.trips import itinerary, selectors
from apps.trips.models import ItineraryItem, TripMember

from .conftest import make_user

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)


def own_place(user, name, locality="Lisbon", note="", **extra):
    return place_services.add_own_place(
        user,
        name=name,
        category="eat",
        locality=locality,
        country="Portugal",
        address="",
        note=note,
        lat=38.71,
        lon=-9.14,
        **extra,
    )


def browser(person):
    client = Client()
    client.force_login(person)
    return client


@pytest.fixture
def friend(other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    return other_user


def test_a_friend_s_places_in_the_trip_s_cities_show(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa", note="Ask for the window table")
    own_place(friend, "Athens bakery", locality="Athens")
    visited = own_place(friend, "Old visit")
    visited.status = SavedPlace.Status.VISITED
    visited.save()

    shared = selectors.shared_places(trip, viewer=user)

    assert shared == [cafe]
    page = browser(user).get(reverse("trips:detail", args=[trip.pk])).content.decode()
    assert "Café Lisboa" in page
    assert "saved by Other" in page
    assert "Athens bakery" not in page
    assert "window table" not in page


def test_your_own_places_are_not_repeated(user, friend, trip):
    own_place(user, "Same café")
    theirs = own_place(friend, "Same café")
    # The same map entry saved by both.
    theirs.place = SavedPlace.objects.get(user=user).place
    theirs.save()

    assert selectors.shared_places(trip, viewer=user) == []


def test_switching_sharing_off_hides_them(user, friend, trip):
    own_place(friend, "Café Lisboa")

    browser(friend).post(reverse("trips:share_places", args=[trip.pk]), {"on": "0"})

    assert selectors.shared_places(trip, viewer=user) == []
    page = browser(friend).get(reverse("trips:detail", args=[trip.pk])).content.decode()
    assert "Your saved places are private on this trip." in page


def test_people_not_on_the_trip_see_nothing(user, trip, make_trip):
    from tests.conftest import make_user

    stranger = make_user("Stranger")
    cafe = own_place(stranger, "Café Lisboa")

    assert selectors.shared_places(trip, viewer=user) == []
    response = browser(user).get(reverse("trips:shared_place", args=[trip.pk, cafe.pk]))
    assert response.status_code == 404
    assert browser(user).get(reverse("places:card", args=[cafe.pk])).status_code == 404


def test_someone_who_left_stops_sharing(user, friend, trip):
    own_place(friend, "Café Lisboa")
    browser(friend).post(reverse("trips:leave", args=[trip.pk]))

    assert selectors.shared_places(trip, viewer=user) == []


def test_a_shared_place_opens_and_goes_on_a_day(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa")
    me = browser(user)

    page = me.get(reverse("trips:shared_place", args=[trip.pk, cafe.pk]))
    assert page.status_code == 200
    assert "Saved by Other" in page.content.decode()
    assert me.get(reverse("places:card", args=[cafe.pk])).status_code == 200

    response = me.post(
        reverse("trips:shared_place_plan", args=[trip.pk, cafe.pk]), {"day": DAY.isoformat()}
    )

    assert response["Location"] == reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    item = ItineraryItem.objects.get()
    assert (item.saved_place, item.date, item.added_by) == (cafe, DAY, user)
    cafe.refresh_from_db()
    assert cafe.status == SavedPlace.Status.SCHEDULED


def test_the_day_page_suggests_shared_places_and_adds_them(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa")
    me = browser(user)
    url = reverse("trips:day", args=[trip.pk, DAY.isoformat()])

    page = me.get(url).content.decode()
    assert "Café Lisboa" in page
    assert "saved by Other" in page

    me.post(url, {"saved_place": cafe.pk, "starts_at": "10:00"})

    assert ItineraryItem.objects.get().saved_place == cafe


def test_a_viewer_sees_but_cannot_plan_them(user, trip, other_user, add_member):
    add_member(other_user, TripMember.Role.VIEWER)
    cafe = own_place(user, "Café Lisboa")
    viewer = browser(other_user)

    assert viewer.get(reverse("trips:shared_place", args=[trip.pk, cafe.pk])).status_code == 200
    response = viewer.post(
        reverse("trips:shared_place_plan", args=[trip.pk, cafe.pk]), {"day": DAY.isoformat()}
    )
    assert response.status_code == 403
    assert not ItineraryItem.objects.exists()


def test_a_shared_place_can_be_saved_to_your_own_list(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa", note="Private note")

    browser(user).post(reverse("trips:shared_place_save", args=[trip.pk, cafe.pk]))

    mine = SavedPlace.objects.get(user=user)
    assert mine.place == cafe.place
    assert mine.note == ""
    # Now it's yours, so it no longer shows as theirs.
    assert selectors.shared_places(trip, viewer=user) == []


def test_the_phone_gets_shared_places_without_private_details(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa", note="Private note")
    cafe.tags = ["secret"]
    cafe.save()

    places = snapshot.build(user)["places"]

    entry = next(place for place in places if place["id"] == cafe.pk)
    assert entry["shared_by"] == "Other"
    assert entry["note"] == "" and entry["tags"] == []
    # The version lets anyone on the trip mark it visited from the phone.
    assert entry["version"] == cafe.version
    assert entry["url"] == reverse("trips:shared_place", args=[trip.pk, cafe.pk])
    # The owner's own places carry no "shared_by".
    own_place(user, "Mine")
    assert all("shared_by" not in p for p in snapshot.build(user)["places"] if p["name"] == "Mine")


def test_someone_else_s_place_cannot_be_marked_visited_from_a_phone(user, friend, trip):
    from apps.travel import sync

    cafe = own_place(friend, "Café Lisboa")

    result = sync.apply_all(
        user,
        [
            {
                "op_id": "1",
                "kind": "place_status",
                "saved_id": cafe.pk,
                "version": cafe.version,
                "status": "visited",
            }
        ],
    )

    cafe.refresh_from_db()
    assert cafe.status == SavedPlace.Status.WANT
    assert result[0]["status"] != "applied"


def test_anyone_on_the_trip_marks_a_shared_place_visited(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa")
    museum = own_place(friend, "Tile Museum")
    museum.category = "museum"
    museum.save()
    me = browser(user)
    url = reverse("trips:shared_place_status", args=[trip.pk, cafe.pk])

    response = me.post(url, {"status": "visited", "version": cafe.version})

    assert response["Location"] == reverse("trips:shared_place", args=[trip.pk, cafe.pk])
    cafe.refresh_from_db()
    assert cafe.status == SavedPlace.Status.VISITED
    # It stays on the trip page, ticked, in its own category's section, and can be undone.
    page = me.get(reverse("trips:detail", args=[trip.pk])).content.decode()
    assert "Café Lisboa" in page
    assert page.index("Eat and drink") < page.index("Café Lisboa") < page.index("Museums")
    assert "✓ Been there" in page
    # Not offered for the plan any more.
    assert (
        "Café Lisboa"
        not in me.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()
    )
    me.post(url, {"status": "want", "version": cafe.version})
    cafe.refresh_from_db()
    assert cafe.status == SavedPlace.Status.WANT


def test_marking_a_shared_place_refuses_other_statuses_and_stale_pages(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa")
    me = browser(user)
    url = reverse("trips:shared_place_status", args=[trip.pk, cafe.pk])

    me.post(url, {"status": "dismissed", "version": cafe.version})
    me.post(url, {"status": "visited", "version": cafe.version + 5})

    cafe.refresh_from_db()
    assert cafe.status == SavedPlace.Status.WANT


def test_the_day_page_suggests_places_in_sections_by_category(user, friend, trip):
    own_place(friend, "Café Lisboa")
    museum = own_place(friend, "Tile Museum")
    museum.category = "museum"
    museum.save()

    page = browser(user).get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()

    def section(label):
        return page.index(f'app-place-section-name">{label}')

    assert section("Eat and drink") < page.index("Café Lisboa") < section("Museums")
    assert section("Museums") < page.index("Tile Museum")


def test_places_in_the_plan_open_their_details_for_everyone_on_the_trip(user, friend, trip):
    TripMember.objects.filter(user=friend).update(share_places=False)
    cafe = own_place(friend, "Café Lisboa")
    mine = own_place(user, "Tile Museum")
    itinerary.add_item(
        friend, trip, date=DAY, starts_at=time(10), ends_at=time(11), saved_place=cafe
    )
    itinerary.add_item(user, trip, date=DAY, starts_at=time(12), ends_at=time(13), saved_place=mine)
    me = browser(user)

    page = me.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()])).content.decode()

    theirs = reverse("trips:shared_place", args=[trip.pk, cafe.pk])
    day_url = reverse("trips:day", args=[trip.pk, DAY.isoformat()])
    back = "?back=" + day_url.replace("/", "%2F")
    assert f'href="{theirs}{back}"' in page
    assert f'href="{reverse("places:detail", args=[mine.pk])}{back}"' in page
    # The place's page leads back to the day it was opened from.
    assert f'class="app-back" href="{day_url}"' in me.get(theirs + back).content.decode()
    opened = me.get(reverse("places:detail", args=[mine.pk]) + back).content.decode()
    assert f'class="app-back" href="{day_url}"' in opened
    # Only this site's own pages.
    elsewhere = me.get(theirs + "?back=//evil.example").content.decode()
    assert "evil.example" not in elsewhere
    # Someone who isn't on the trip doesn't see it.
    stranger = browser(make_user("Stranger"))
    assert stranger.get(theirs).status_code == 404
    # Today's plan on the phone opens them too.
    [day] = [d for d in snapshot.build(user)["trips"][0]["days"] if d["date"] == DAY.isoformat()]
    assert [item["details_url"] for item in day["items"]] == [
        theirs,
        reverse("places:detail", args=[mine.pk]),
    ]


def test_a_place_s_page_links_to_its_reviews_on_google(user, friend, trip):
    cafe = own_place(friend, "Café Lisboa")
    mine = own_place(user, "Tile Museum")
    me = browser(user)

    reviews = "https://www.google.com/maps/search/?api=1&amp;query=Caf%C3%A9+Lisboa%2C+Lisbon"
    assert (
        reviews in me.get(reverse("trips:shared_place", args=[trip.pk, cafe.pk])).content.decode()
    )
    page = me.get(reverse("places:detail", args=[mine.pk])).content.decode()
    assert "query=Tile+Museum%2C+Lisbon" in page
    assert "Reviews on Google" in page
