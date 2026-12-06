import json
import uuid
from datetime import date, time
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import translation
from py_vapid import Vapid
from pywebpush import WebPushException

from apps.places import services as place_services
from apps.places.models import SavedPlace
from apps.travel import push, sync
from apps.travel.models import PushSubscription
from apps.trips import itinerary, services
from apps.trips.models import ItineraryItem, TripMember

from .places_data import MUSEUM, PASTEIS, found

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)
# Time Out Market, about 6 km from Belém: too far to count as near.
FAR = {**PASTEIS, "osm_id": 555, "name": "Time Out Market", "lat": "38.7069", "lon": "-9.1459",
       "namedetails": {}}  # fmt: skip
# A café and a garden a few hundred metres from Pastéis de Belém.
NEAR = {**PASTEIS, "osm_id": 556, "name": "Café do Mosteiro", "lat": "38.6979", "lon": "-9.2060",
        "namedetails": {}}  # fmt: skip
GARDEN = {**PASTEIS, "osm_id": 557, "name": "Jardim de Belém", "lat": "38.6965",
          "lon": "-9.2045", "namedetails": {}}  # fmt: skip


def save(user, data):
    saved, _created = place_services.save_from_osm(user, found(data))
    return saved


def add(user, trip, saved=None, start=time(10), end=time(11), title=""):
    return itinerary.add_item(
        user, trip, date=DAY, starts_at=start, ends_at=end, saved_place=saved, title=title
    )


def status(saved):
    saved.refresh_from_db()
    return saved.status


# Skip and put back


def test_skipping_a_stop_puts_its_place_back_on_the_list(user, trip):
    pasteis = save(user, PASTEIS)
    item = add(user, trip, pasteis)

    itinerary.skip_item(user, item, version=1)

    item.refresh_from_db()
    assert item.status == ItineraryItem.Status.SKIPPED
    assert status(pasteis) == SavedPlace.Status.WANT


def test_putting_a_skipped_stop_back_schedules_it_again(user, trip):
    pasteis = save(user, PASTEIS)
    item = itinerary.skip_item(user, add(user, trip, pasteis), version=1)

    itinerary.restore_item(user, item, version=2)

    assert status(pasteis) == SavedPlace.Status.SCHEDULED


def test_a_place_planned_on_another_day_stays_scheduled_when_one_is_skipped(user, trip):
    pasteis = save(user, PASTEIS)
    item = add(user, trip, pasteis)
    itinerary.add_item(
        user, trip, date=date(2027, 5, 3), starts_at=time(9), ends_at=time(10), saved_place=pasteis
    )

    itinerary.skip_item(user, item, version=1)

    assert status(pasteis) == SavedPlace.Status.SCHEDULED


def test_only_stops_still_to_come_can_be_skipped(user, trip):
    item = itinerary.set_done(user, add(user, trip, title="Lunch"), version=1, done=True)

    with pytest.raises(services.TripError):
        itinerary.skip_item(user, item, version=2)


def test_skipped_stops_raise_no_warnings_and_have_no_legs(user, trip):
    add(user, trip, title="Breakfast", start=time(9), end=time(10))
    clash = add(user, trip, title="Tour", start=time(9, 30), end=time(11))
    itinerary.skip_item(user, clash, version=1)
    items = list(trip.items.filter(date=DAY).select_related("place"))

    assert not any(itinerary.day_warnings(items).values())


def test_quieter_days_are_suggested_for_a_skipped_place(user, trip):
    add(user, trip, title="Busy", start=time(9), end=time(10))
    itinerary.add_item(
        user, trip, date=date(2027, 5, 1), starts_at=time(9), ends_at=time(10), title="Also busy"
    )

    days = itinerary.free_days(trip, excluding=DAY)

    # Empty days first, then the one with a stop; never the day it was skipped from.
    assert days == [date(2027, 5, 3), date(2027, 5, 4), date(2027, 5, 1)]


# Running late


def test_running_late_moves_this_and_every_later_stop(user, trip):
    first = add(user, trip, title="Breakfast", start=time(9), end=time(10))
    second = add(user, trip, title="Museum", start=time(10, 30), end=time(12))
    third = add(user, trip, title="Lunch", start=time(13), end=time(14))

    moved = itinerary.delay_from(user, second, version=1, minutes=30)

    assert [m.pk for m in moved] == [second.pk, third.pk]
    for stop, start in ((first, time(9)), (second, time(11)), (third, time(13, 30))):
        stop.refresh_from_db()
        assert stop.starts_at == start


def test_running_late_leaves_finished_and_skipped_stops_alone(user, trip):
    first = add(user, trip, title="Now", start=time(9), end=time(10))
    skipped = itinerary.skip_item(
        user, add(user, trip, title="Gone", start=time(11), end=time(12)), version=1
    )

    itinerary.delay_from(user, first, version=1, minutes=15)

    skipped.refresh_from_db()
    assert skipped.starts_at == time(11)


@pytest.mark.parametrize("minutes", [0, 24 * 60, "30"])
def test_unreasonable_delays_are_refused(user, trip, minutes):
    item = add(user, trip, title="Lunch")

    with pytest.raises(services.TripError):
        itinerary.delay_from(user, item, version=1, minutes=minutes)


def test_a_viewer_cannot_re_plan(other_user, user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)
    item = add(user, trip, title="Lunch")

    with pytest.raises(services.TripError):
        itinerary.skip_item(other_user, item, version=1)
    with pytest.raises(services.TripError):
        itinerary.delay_from(other_user, item, version=1, minutes=15)


# Suggestions while planning


def test_saved_places_near_the_day_s_stops_are_suggested(user, trip):
    pasteis = save(user, PASTEIS)
    anchor = add(user, trip, pasteis)
    near = save(user, NEAR)
    save(user, FAR)
    items = list(trip.items.filter(date=DAY).select_related("place"))

    found = itinerary.suggestions(SavedPlace.objects.filter(user=user), items, [])

    assert [s.saved for s in found] == [near]
    assert found[0].after == anchor
    assert found[0].metres < 400


def test_must_see_places_are_suggested_first(user, trip):
    add(user, trip, save(user, PASTEIS))
    garden = save(user, GARDEN)  # the closer of the two
    near = save(user, NEAR)
    place_services.update_details(
        user, near, version=1, category="eat", must_see=True, note="", tags=""
    )
    items = list(trip.items.filter(date=DAY).select_related("place"))

    found = itinerary.suggestions(SavedPlace.objects.filter(user=user), items, [])

    assert [s.saved for s in found] == [near, garden]


def test_places_further_than_a_kilometre_are_not_suggested(user, trip):
    add(user, trip, save(user, PASTEIS))
    save(user, MUSEUM)  # about 1.3 km away
    items = list(trip.items.filter(date=DAY).select_related("place"))

    assert itinerary.suggestions(SavedPlace.objects.filter(user=user), items, []) == []


def test_an_empty_day_suggests_waiting_places_in_its_city(user, trip):
    waiting = place_services.add_own_place(
        user, name="Tasca", category="eat", locality="Lisbon", country="", address="", note=""
    )
    elsewhere = place_services.add_own_place(
        user, name="Taverna", category="eat", locality="Athens", country="", address="", note=""
    )
    cities = itinerary.trip_days(trip)[DAY]

    found = itinerary.suggestions(SavedPlace.objects.filter(user=user), [], cities)

    assert [s.saved for s in found] == [waiting]
    assert elsewhere not in [s.saved for s in found]


def test_scheduled_and_visited_places_are_not_suggested(user, trip):
    add(user, trip, save(user, PASTEIS))
    near = save(user, NEAR)
    place_services.set_status(user, near, version=1, status="visited")
    items = list(trip.items.filter(date=DAY).select_related("place"))

    assert itinerary.suggestions(SavedPlace.objects.filter(user=user), items, []) == []


# Screens


def test_the_day_page_offers_nearby_places_with_one_tap(owner_client, user, trip):
    add(user, trip, save(user, PASTEIS))
    near = save(user, NEAR)
    url = reverse("trips:day", args=[trip.pk, DAY.isoformat()])

    content = owner_client.get(url).content.decode()
    assert "Saved places near this day's stops" in content
    assert "Add at 11:00" in content

    owner_client.post(url, {"saved_place": near.pk, "starts_at": "11:00"})
    assert trip.items.filter(saved_place=near, starts_at=time(11)).exists()


def test_skipping_from_the_day_page_suggests_quieter_days(owner_client, user, trip):
    item = add(user, trip, save(user, PASTEIS))

    response = owner_client.post(
        reverse("trips:item_skip", args=[trip.pk, item.pk]), {"version": 1}, follow=True
    )

    assert "back on your list to visit. Quieter days:" in response.content.decode()


def test_running_late_from_the_day_page(owner_client, user, trip):
    item = add(user, trip, title="Lunch", start=time(13), end=time(14))

    owner_client.post(
        reverse("trips:item_delay", args=[trip.pk, item.pk]), {"version": 1, "minutes": "30"}
    )

    item.refresh_from_db()
    assert item.starts_at == time(13, 30)


def test_putting_back_from_the_day_page(owner_client, user, trip):
    item = itinerary.skip_item(user, add(user, trip, title="Lunch"), version=1)

    owner_client.post(reverse("trips:item_restore", args=[trip.pk, item.pk]), {"version": 2})

    item.refresh_from_db()
    assert item.status == "planned"


# Offline re-planning


def op(kind, **fields):
    return {"op_id": str(uuid.uuid4()), "kind": kind, **fields}


def test_skip_put_back_and_delay_work_from_the_phone(user, trip):
    item = add(user, trip, title="Lunch", start=time(13), end=time(14))

    results = sync.apply_all(
        user,
        [
            op("item_skip", item_id=item.pk, version=1),
            op("item_restore", item_id=item.pk, version=2),
            op("item_delay", item_id=item.pk, version=3, minutes=15),
        ],
    )

    assert [r["status"] for r in results] == ["applied"] * 3
    assert results[-1]["current"]["starts_at"] == "13:15"


def test_a_stale_skip_from_the_phone_is_a_conflict(user, trip):
    item = add(user, trip, title="Lunch")
    itinerary.delay_from(user, item, version=1, minutes=15)

    [result] = sync.apply_all(user, [op("item_skip", item_id=item.pk, version=1)])

    assert result["status"] == "conflict"


# Morning summary


@pytest.fixture
def push_on(settings):
    settings.VAPID_PUBLIC_KEY = "public"
    settings.VAPID_PRIVATE_KEY = "private"
    settings.VAPID_SUBJECT = "mailto:test@example.com"
    settings.PUSH_ENABLED = True


def member(user, trip):
    membership = trip.members.get(user=user)
    membership.morning_summary = True
    membership.save()
    return membership


def test_the_summary_tells_the_day_s_plan_and_nearby_places(user, trip):
    add(user, trip, save(user, PASTEIS), start=time(9, 30), end=time(10, 30))
    add(user, trip, title="Lunch", start=time(13), end=time(14))
    save(user, NEAR)

    payload = push.summary_for(member(user, trip), DAY)

    assert payload["title"] == "Today in Lisbon"
    assert payload["body"] == (
        "2 stops, the first at 09:30: Pastéis de Belém. "
        "Saved places near today's stops: Café do Mosteiro"
    )
    assert payload["url"] == "/today/"


def test_the_summary_is_in_the_person_s_language(user, trip):
    user.locale = "el"
    user.save()

    payload = push.summary_for(member(user, trip), DAY)

    assert payload["title"].startswith("Σήμερα")


def test_no_summary_on_days_outside_the_trip(user, trip):
    assert push.summary_for(member(user, trip), date(2027, 6, 1)) is None


def test_summaries_go_only_to_people_who_switched_them_on(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    member(user, trip)
    PushSubscription.objects.create(
        user=user, endpoint="https://push.example/1", p256dh="k", auth="a"
    )
    PushSubscription.objects.create(
        user=other_user, endpoint="https://push.example/2", p256dh="k", auth="a"
    )

    with patch("apps.travel.push.webpush") as webpush:
        people, delivered = push.send_all(DAY)

    assert (people, delivered) == (1, 1)
    sent = webpush.call_args.kwargs
    assert sent["subscription_info"]["endpoint"] == "https://push.example/1"
    assert json.loads(sent["data"])["title"] == "Today in Lisbon"


def test_a_phone_that_unsubscribed_is_forgotten(user, trip):
    member(user, trip)
    PushSubscription.objects.create(
        user=user, endpoint="https://push.example/1", p256dh="k", auth="a"
    )
    gone = WebPushException("gone", response=MagicMock(status_code=410))

    with patch("apps.travel.push.webpush", side_effect=gone):
        assert push.send_all(DAY) == (1, 0)

    assert not PushSubscription.objects.exists()


def test_the_command_refuses_without_keys(settings):
    settings.PUSH_ENABLED = False

    with pytest.raises(CommandError):
        call_command("send_morning_summaries")


def test_generated_keys_are_usable_for_signing():
    out = StringIO()
    call_command("vapid_keys", stdout=out)
    keys = dict(line.split("=", 1) for line in out.getvalue().splitlines())

    vapid = Vapid.from_string(private_key=keys["VAPID_PRIVATE_KEY"])
    headers = vapid.sign({"sub": "mailto:test@example.com", "aud": "https://push.example"})

    assert "Authorization" in headers or "authorization" in headers
    assert len(keys["VAPID_PUBLIC_KEY"]) == 87  # 65 bytes, base64url without padding


def test_switching_the_summary_on_and_off_is_per_person(
    owner_client, user, other_user, trip, add_member, push_on
):
    theirs = add_member(other_user, TripMember.Role.EDITOR)
    url = reverse("trips:morning_summary", args=[trip.pk])

    owner_client.post(url, {"on": "1"})
    assert trip.members.get(user=user).morning_summary
    theirs.refresh_from_db()
    assert not theirs.morning_summary

    owner_client.post(url, {"on": "0"})
    assert not trip.members.get(user=user).morning_summary


def test_the_switch_shows_only_when_push_is_set_up(owner_client, trip, settings):
    settings.PUSH_ENABLED = False
    url = reverse("trips:detail", args=[trip.pk])
    assert "Morning summary" not in owner_client.get(url).content.decode()

    settings.PUSH_ENABLED = True
    settings.VAPID_PUBLIC_KEY = "the-public-key"
    content = owner_client.get(url).content.decode()
    assert 'data-push-enable="the-public-key"' in content


def test_subscribing_stores_the_phone(owner_client, user):
    body = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/abc",
        "keys": {"p256dh": "key", "auth": "secret"},
    }

    response = owner_client.post(
        reverse("travel:push_subscribe"), json.dumps(body), content_type="application/json"
    )

    assert response.status_code == 200
    assert PushSubscription.objects.get().user == user


@pytest.mark.parametrize(
    "body",
    [
        {"endpoint": "http://insecure.example/x", "keys": {"p256dh": "k", "auth": "a"}},
        {"endpoint": "https://fcm.googleapis.com/fcm/send/x"},
        {"endpoint": "https://192.168.1.10/internal", "keys": {"p256dh": "k", "auth": "a"}},
        {
            "endpoint": "https://evil.example/web.push.apple.com",
            "keys": {"p256dh": "k", "auth": "a"},
        },
        {"keys": {"p256dh": "k", "auth": "a"}},
    ],
)
def test_odd_subscriptions_are_refused(owner_client, body):
    response = owner_client.post(
        reverse("travel:push_subscribe"), json.dumps(body), content_type="application/json"
    )

    assert response.status_code == 400


def test_unsubscribing_removes_only_my_phone(owner_client, user, other_user):
    PushSubscription.objects.create(
        user=user, endpoint="https://push.example/mine", p256dh="k", auth="a"
    )
    PushSubscription.objects.create(
        user=other_user, endpoint="https://push.example/theirs", p256dh="k", auth="a"
    )

    owner_client.post(
        reverse("travel:push_unsubscribe"),
        json.dumps({"endpoint": "https://push.example/theirs"}),
        content_type="application/json",
    )

    assert PushSubscription.objects.count() == 2


def test_the_service_worker_shows_summaries_and_opens_only_this_app(client, db):
    script = client.get("/sw.js").content.decode()

    assert 'addEventListener("push"' in script
    assert "target.origin === self.location.origin" in script


def test_greek_titles_use_the_city_name(user, trip):
    with translation.override("el"):
        user.locale = "el"
        user.save()
        assert "Lisbon" in push.summary_for(member(user, trip), DAY)["title"]


def test_stops_already_done_still_count_for_suggestions(user, trip):
    anchor = itinerary.set_done(user, add(user, trip, save(user, PASTEIS)), version=1, done=True)
    near = save(user, NEAR)
    items = list(trip.items.filter(date=DAY).select_related("place"))

    found = itinerary.suggestions(SavedPlace.objects.filter(user=user), items, [])

    assert [(s.saved, s.after) for s in found] == [(near, anchor)]


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://fcm.googleapis.com/fcm/send/abc",
        "https://web.push.apple.com/QGuQ",
        "https://api.push.apple.com/3/device/x",
        "https://updates.push.services.mozilla.com/wpush/v2/x",
        "https://wns2-par02p.notify.windows.com/w/?token=x",
    ],
)
def test_the_push_services_browsers_use_are_accepted(endpoint):
    from apps.travel.views import is_push_service

    assert is_push_service(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/abc",
        "https://fcm.googleapis.com.evil.example/x",
        "https://notapple-push.apple.com.evil.example/x",
        "https://localhost/x",
    ],
)
def test_other_addresses_are_not_push_services(endpoint):
    from apps.travel.views import is_push_service

    assert not is_push_service(endpoint)
