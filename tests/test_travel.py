import json
import uuid
from datetime import date, time

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.places import services as place_services
from apps.places.models import SavedPlace
from apps.travel import snapshot, sync
from apps.travel.models import LocationPin, SyncOp
from apps.trips import itinerary
from apps.trips.models import ItineraryItem, TripMember

from .places_data import MUSEUM, PASTEIS, found

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)


@pytest.fixture
def plan(user, trip):
    pasteis, _created = place_services.save_from_osm(user, found(PASTEIS))
    museum, _created = place_services.save_from_osm(user, found(MUSEUM))
    first = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(10), ends_at=time(11), saved_place=pasteis
    )
    second = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(11, 30), ends_at=time(13), saved_place=museum
    )
    return first, second


def op(kind, **fields):
    return {"op_id": str(uuid.uuid4()), "kind": kind, **fields}


# The snapshot


def test_the_snapshot_holds_current_trips_with_their_plans(user, trip, plan, make_trip):
    make_trip(name="Long ago", starts_on=date(2020, 1, 1), ends_on=date(2020, 1, 2))

    data = snapshot.build(user)

    assert [t["name"] for t in data["trips"]] == ["Lisbon weekend"]
    day = next(d for d in data["trips"][0]["days"] if d["date"] == DAY.isoformat())
    first, second = day["items"]
    assert (first["starts_at"], first["name"]) == ("10:00", "Pastéis de Belém")
    assert first["place"]["lat"] == 38.6975
    assert first["leg"] is None
    assert second["leg"]["mode"] == "walk"
    assert "travelmode=walking" in second["leg"]["directions_url"]
    assert second["can_edit"] is True


def test_the_snapshot_holds_saved_places_except_those_not_going(user, plan):
    dropped = place_services.add_own_place(
        user, name="Skip it", category="eat", locality="", country="", address="", note=""
    )
    place_services.set_status(user, dropped, version=1, status="dismissed")

    names = [p["name"] for p in snapshot.build(user)["places"]]

    assert "Pastéis de Belém" in names
    assert "Skip it" not in names


def test_the_snapshot_holds_only_my_own_things(user, other_user, plan, make_trip):
    make_trip(owner=other_user, name="Their trip")
    place_services.save_from_osm(other_user, found(PASTEIS))
    LocationPin.objects.create(
        user=other_user, lat=1, lon=1, saved_at=timezone.now(), client_id=uuid.uuid4()
    )

    data = snapshot.build(user)

    assert [t["name"] for t in data["trips"]] == ["Lisbon weekend"]
    assert len(data["places"]) == 2
    assert data["pins"] == []


def test_the_snapshot_is_in_the_user_s_language(user, plan):
    user.locale = "el"
    user.save()

    data = snapshot.build(user)

    assert data["language"] == "el"
    assert data["places"][0]["status_label"] == "Προγραμματισμένο"


# Applying changes


def test_ticking_a_stop_off_offline_marks_the_place_visited(user, plan):
    first, _second = plan

    [result] = sync.apply_all(user, [op("item_done", item_id=first.pk, version=1, done=True)])

    assert result["status"] == "applied"
    assert result["current"]["status"] == "done"
    assert SavedPlace.objects.get(pk=first.saved_place_id).status == "visited"


def test_a_change_sent_twice_is_applied_once(user, plan):
    first, _second = plan
    change = op("item_done", item_id=first.pk, version=1, done=True)

    once = sync.apply_all(user, [change])
    twice = sync.apply_all(user, [change])

    assert once == twice
    first.refresh_from_db()
    assert first.version == 2
    assert SyncOp.objects.count() == 1


def test_a_change_to_something_changed_elsewhere_is_a_conflict(user, plan):
    first, _second = plan
    itinerary.update_item(
        user,
        first,
        version=1,
        date=DAY,
        starts_at=time(9),
        ends_at=time(10),
        title="",
        note="Changed on the laptop",
    )

    [result] = sync.apply_all(
        user, [op("item_note", item_id=first.pk, version=1, note="From phone")]
    )

    assert result["status"] == "conflict"
    assert result["current"] == {
        "version": 2,
        "status": "planned",
        "note": "Changed on the laptop",
        "starts_at": "09:00",
        "ends_at": "10:00",
    }
    first.refresh_from_db()
    assert first.note == "Changed on the laptop"


def test_keeping_mine_after_a_conflict_applies_on_top(user, plan):
    first, _second = plan
    itinerary.set_done(user, first, version=1, done=True)

    [result] = sync.apply_all(user, [op("item_note", item_id=first.pk, version=2, note="Mine")])

    assert result["status"] == "applied"
    first.refresh_from_db()
    assert (first.note, first.status) == ("Mine", "done")


def test_changes_to_different_stops_never_conflict(user, plan):
    first, second = plan

    results = sync.apply_all(
        user,
        [
            op("item_done", item_id=first.pk, version=1, done=True),
            op("item_note", item_id=second.pk, version=1, note="Book tickets"),
        ],
    )

    assert [r["status"] for r in results] == ["applied", "applied"]


def test_changing_a_stop_s_time_offline(user, plan):
    first, _second = plan

    sync.apply_all(
        user, [op("item_time", item_id=first.pk, version=1, starts_at="10:30", ends_at="11:15")]
    )

    first.refresh_from_db()
    assert (first.starts_at, first.ends_at) == (time(10, 30), time(11, 15))


def test_marking_a_place_visited_and_noting_it_offline(user, plan):
    saved = SavedPlace.objects.get(place__osm_id=7654321)

    results = sync.apply_all(
        user,
        [
            op("place_status", saved_id=saved.pk, version=saved.version, status="visited"),
            op("place_note", saved_id=saved.pk, version=saved.version + 1, note="Loved the boats"),
        ],
    )

    assert [r["status"] for r in results] == ["applied", "applied"]
    saved.refresh_from_db()
    assert (saved.status, saved.note) == ("visited", "Loved the boats")


def test_pins_saved_offline_arrive_once_and_can_be_removed(user, trip):
    pin_id = str(uuid.uuid4())
    add = op(
        "pin_add",
        client_id=pin_id,
        kind_of_pin="hotel",
        label="",
        lat=38.71,
        lon=-9.14,
        accuracy=12.4,
        saved_at="2027-05-02T09:15:00+01:00",
        trip_id=trip.pk,
    )

    sync.apply_all(user, [add, {**add, "op_id": str(uuid.uuid4())}])

    pin = LocationPin.objects.get()
    assert (pin.kind, pin.accuracy, pin.trip) == ("hotel", 12, trip)
    sync.apply_all(user, [op("pin_remove", client_id=pin_id)])
    assert not LocationPin.objects.exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "pin_add", "client_id": "not-a-uuid", "lat": 1, "lon": 1},
        {"kind": "pin_add", "client_id": str(uuid.uuid4()), "lat": 95, "lon": 1},
        {"kind": "pin_add", "client_id": str(uuid.uuid4()), "lat": "x", "lon": 1},
        {"kind": "item_done", "item_id": "1", "version": 1},
        {"kind": "item_time", "item_id": 1, "version": 1, "starts_at": "noon", "ends_at": "13:00"},
        {"kind": "self_destruct"},
    ],
)
def test_changes_that_cannot_be_read_are_rejected_without_harm(user, plan, bad):
    [result] = sync.apply_all(user, [{"op_id": str(uuid.uuid4()), **bad}])

    assert result["status"] == "rejected"


def test_someone_else_s_stops_and_places_cannot_be_changed(user, other_user, plan):
    first, _second = plan

    results = sync.apply_all(
        other_user,
        [
            op("item_done", item_id=first.pk, version=1, done=True),
            op("place_status", saved_id=first.saved_place_id, version=1, status="visited"),
        ],
    )

    assert [r["status"] for r in results] == ["rejected", "rejected"]
    first.refresh_from_db()
    assert first.status == "planned"


def test_a_viewer_cannot_change_the_plan_from_the_phone(user, other_user, trip, plan, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    [result] = sync.apply_all(
        other_user, [op("item_done", item_id=plan[0].pk, version=1, done=True)]
    )

    assert result["status"] == "rejected"
    assert snapshot.build(other_user)["trips"][0]["days"][1]["items"][0]["can_edit"] is False


def test_another_person_cannot_take_over_a_pin_id(user, other_user):
    pin_id = str(uuid.uuid4())
    sync.apply_all(user, [op("pin_add", client_id=pin_id, lat=1, lon=1)])

    [result] = sync.apply_all(other_user, [op("pin_add", client_id=pin_id, lat=2, lon=2)])

    assert result["status"] == "rejected"
    assert LocationPin.objects.get().user == user


def test_one_person_s_change_ids_do_not_answer_for_another(user, other_user, plan):
    change = op("pin_add", client_id=str(uuid.uuid4()), lat=1, lon=1)
    sync.apply_all(user, [change])

    [result] = sync.apply_all(other_user, [{**change, "client_id": str(uuid.uuid4())}])

    assert result["status"] == "applied"
    assert LocationPin.objects.filter(user=other_user).count() == 1


# Endpoints and screen


def test_the_endpoints_answer_401_when_signed_out(client):
    assert client.get(reverse("travel:snapshot")).status_code == 401
    assert (
        client.post(reverse("travel:sync"), "{}", content_type="application/json").status_code
        == 401
    )


def test_sync_needs_the_csrf_token(user):
    from django.test import Client

    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)

    assert (
        strict.post(reverse("travel:sync"), "{}", content_type="application/json").status_code
        == 403
    )


def test_the_endpoints_round_trip(owner_client, plan):
    first, _second = plan
    body = json.dumps({"ops": [op("item_done", item_id=first.pk, version=1, done=True)]})

    response = owner_client.post(reverse("travel:sync"), body, content_type="application/json")
    fresh = owner_client.get(reverse("travel:snapshot")).json()

    assert response.json()["results"][0]["status"] == "applied"
    day = next(d for d in fresh["trips"][0]["days"] if d["date"] == DAY.isoformat())
    assert day["items"][0]["status"] == "done"
    assert owner_client.get(reverse("travel:snapshot"))["Cache-Control"].startswith("max-age=0")


def test_a_body_that_is_not_json_is_refused(owner_client):
    response = owner_client.post(reverse("travel:sync"), "nope", content_type="application/json")

    assert response.status_code == 400


def test_the_today_screen_carries_its_text_and_scripts(owner_client):
    content = owner_client.get(reverse("travel:today")).content.decode()

    assert 'id="today-text"' in content
    assert "js/today.js" in content
    assert "js/travel-sync.js" in content


def test_logging_out_is_set_to_wipe_the_phone_first(owner_client):
    content = owner_client.get(reverse("accounts:profile")).content.decode()

    assert "data-logout" in content


def test_stops_stay_scheduled_items_after_sync(user, plan):
    # Ticking off and back on returns the place to scheduled, as on the website.
    first, _second = plan
    sync.apply_all(user, [op("item_done", item_id=first.pk, version=1, done=True)])
    sync.apply_all(user, [op("item_done", item_id=first.pk, version=2, done=False)])

    assert ItineraryItem.objects.get(pk=first.pk).status == "planned"
    assert SavedPlace.objects.get(pk=first.saved_place_id).status == "scheduled"


# The journal and the packing list, offline


def test_the_snapshot_holds_the_journal_and_the_packing_list(user, trip):
    from apps.trips import services as trip_services

    trip_services.save_journal(user, trip, date(2027, 5, 2), "Sunset")
    trip_services.add_packing(user, trip, ["Passport"])

    data = snapshot.build(user)["trips"][0]

    assert data["days"][1]["journal"] == "Sunset"
    assert data["packing"][0]["text"] == "Passport"


def test_a_journal_written_offline_arrives(user, trip):
    [result] = sync.apply_all(
        user, [op("journal", trip_id=trip.pk, date="2027-05-02", text="Tiles", base="")]
    )

    assert result["status"] == "applied"
    assert trip.journal.get().text == "Tiles"


def test_a_journal_someone_else_changed_is_a_conflict(user, other_user, trip, add_member):
    from apps.trips import services as trip_services

    add_member(other_user, TripMember.Role.EDITOR)
    trip_services.save_journal(other_user, trip, date(2027, 5, 2), "Theirs")

    [result] = sync.apply_all(
        user, [op("journal", trip_id=trip.pk, date="2027-05-02", text="Mine", base="")]
    )

    assert result["status"] == "conflict"
    assert result["current"] == {"text": "Theirs"}
    assert trip.journal.get().text == "Theirs"

    [again] = sync.apply_all(
        user, [op("journal", trip_id=trip.pk, date="2027-05-02", text="Mine", base="Theirs")]
    )
    assert again["status"] == "applied"
    assert trip.journal.get().text == "Mine"


def test_packing_added_twice_offline_arrives_once_and_ticks(user, trip):
    client_id = str(uuid.uuid4())
    add = op("packing_add", trip_id=trip.pk, client_id=client_id, text="Passport")

    sync.apply_all(user, [add])
    sync.apply_all(user, [{**add, "op_id": str(uuid.uuid4())}])
    [tick] = sync.apply_all(
        user, [op("packing_toggle", trip_id=trip.pk, client_id=client_id, packed=True)]
    )

    assert trip.packing.count() == 1
    assert tick["status"] == "applied"
    assert trip.packing.get().packed


def test_a_viewer_cannot_change_the_packing_list_or_journal(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)

    results = sync.apply_all(
        other_user,
        [
            op("packing_add", trip_id=trip.pk, client_id=str(uuid.uuid4()), text="Hat"),
            op("journal", trip_id=trip.pk, date="2027-05-02", text="Hi", base=""),
        ],
    )

    assert [result["status"] for result in results] == ["rejected", "rejected"]
    assert not trip.packing.exists()


def test_someone_outside_the_trip_cannot_reach_its_lists(other_user, trip):
    [result] = sync.apply_all(
        other_user, [op("journal", trip_id=trip.pk, date="2027-05-02", text="x", base="")]
    )

    assert result["status"] == "rejected"


def test_marking_a_place_the_group_shared_visited_offline(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    TripMember.objects.filter(user=user).update(share_places=True)
    saved = place_services.add_own_place(
        user,
        name="Café Lisboa",
        category="eat",
        locality="Lisbon",
        country="Portugal",
        address="",
        note="Private",
        lat=38.71,
        lon=-9.14,
    )

    [shared] = snapshot.build(other_user)["places"]
    assert (shared["id"], shared["version"], shared["shared_by"]) == (
        saved.pk,
        saved.version,
        "Owner",
    )
    [result] = sync.apply_all(
        other_user,
        [
            op(
                "place_status",
                saved_id=saved.pk,
                version=shared["version"],
                status="visited",
                trip_id=trip.pk,
            )
        ],
    )

    assert result["status"] == "applied"
    saved.refresh_from_db()
    assert saved.status == SavedPlace.Status.VISITED
    # Still on the phone, ticked, so it can be undone.
    assert snapshot.build(other_user)["places"][0]["status"] == "visited"


def test_a_place_not_shared_with_the_trip_cannot_be_marked(user, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    TripMember.objects.filter(user=user).update(share_places=False)
    saved = place_services.add_own_place(
        user,
        name="Café Lisboa",
        category="eat",
        locality="Lisbon",
        country="Portugal",
        address="",
        note="",
        lat=38.71,
        lon=-9.14,
    )

    [result] = sync.apply_all(
        other_user,
        [
            op(
                "place_status",
                saved_id=saved.pk,
                version=saved.version,
                status="visited",
                trip_id=trip.pk,
            )
        ],
    )

    assert result["status"] == "rejected"
    saved.refresh_from_db()
    assert saved.status == SavedPlace.Status.WANT
