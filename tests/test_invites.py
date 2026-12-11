"""Inviting people to a trip with a shared link."""

from datetime import date, time

import pytest
from django.urls import reverse

from apps.places import services as place_services
from apps.travel import snapshot
from apps.trips import itinerary, services
from apps.trips.models import ItineraryItem, TripMember

from .conftest import make_user
from .places_data import PASTEIS, found

pytestmark = pytest.mark.django_db

DAY = date(2027, 5, 2)


def link_of(owner_client, trip):
    page = owner_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()
    trip.refresh_from_db()
    url = reverse("trips:join", args=[trip.invite_token])
    assert url in page
    return url


@pytest.fixture
def friend_client(client, other_user):
    client.force_login(other_user)
    return client


@pytest.fixture
def owner_client(user):
    from django.test import Client

    browser = Client()
    browser.force_login(user)
    return browser


def test_the_owner_sees_a_link_to_share(owner_client, trip):
    page = owner_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()

    assert "data-share-url=" in page
    assert len(trip.__class__.objects.get(pk=trip.pk).invite_token) >= 40


def test_someone_with_the_link_sees_the_trip_and_joins_as_an_editor(
    owner_client, friend_client, trip, other_user
):
    url = link_of(owner_client, trip)

    page = friend_client.get(url).content.decode()
    assert "Lisbon weekend" in page
    assert "Owner invited you to" in page
    assert not TripMember.objects.filter(user=other_user).exists()

    response = friend_client.post(url)

    assert response["Location"] == reverse("trips:detail", args=[trip.pk])
    member = TripMember.objects.get(trip=trip, user=other_user, left_at__isnull=True)
    assert member.role == TripMember.Role.EDITOR


def test_signed_out_people_sign_in_first_and_come_back(owner_client, client, trip):
    url = link_of(owner_client, trip)

    response = client.get(url)

    assert response.status_code == 302
    assert reverse("accounts:login") in response["Location"]
    assert "next=" in response["Location"]


def test_joining_twice_keeps_one_membership(owner_client, friend_client, trip, other_user):
    url = link_of(owner_client, trip)
    friend_client.post(url)
    friend_client.post(url)

    assert TripMember.objects.filter(trip=trip, user=other_user, left_at__isnull=True).count() == 1
    # Opening the link again goes straight to the trip.
    assert friend_client.get(url)["Location"] == reverse("trips:detail", args=[trip.pk])


@pytest.mark.parametrize("token", ["wrong", "x" * 43])
def test_a_wrong_link_lets_nobody_in(friend_client, trip, other_user, token):
    response = friend_client.post(reverse("trips:join", args=[token]))

    assert response.status_code == 404
    assert not TripMember.objects.filter(user=other_user).exists()


def test_a_new_link_stops_the_old_one(owner_client, friend_client, trip, other_user):
    old = link_of(owner_client, trip)

    owner_client.post(reverse("trips:invite_renew", args=[trip.pk]))

    assert friend_client.post(old).status_code == 404
    assert link_of(owner_client, trip) != old


def test_a_deleted_trip_cannot_be_joined(owner_client, friend_client, trip, user):
    url = link_of(owner_client, trip)
    services.delete_trip(user, trip, version=trip.version)

    assert friend_client.post(url).status_code == 404


def test_everyone_on_the_trip_sees_and_renews_the_link(owner_client, friend_client, trip):
    url = link_of(owner_client, trip)
    friend_client.post(url)
    token = trip.invite_token

    page = friend_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()
    assert token in page
    friend_client.post(reverse("trips:invite_renew", args=[trip.pk]))
    trip.refresh_from_db()
    assert trip.invite_token != token


def test_a_member_sees_and_changes_the_whole_plan(
    owner_client, friend_client, trip, user, other_user
):
    saved, _ = place_services.save_from_osm(user, found(PASTEIS))
    item = itinerary.add_item(
        user, trip, date=DAY, starts_at=time(10, 0), ends_at=time(11, 0), saved_place=saved
    )
    friend_client.post(link_of(owner_client, trip))

    # The trip is in their list, on its day page, and on their phone for offline use.
    assert trip.name in friend_client.get(reverse("trips:list")).content.decode()
    day = friend_client.get(reverse("trips:day", args=[trip.pk, DAY.isoformat()]))
    assert day.status_code == 200
    assert saved.place.display_name in day.content.decode()
    assert [entry["id"] for entry in snapshot.build(other_user)["trips"]] == [trip.pk]

    # They can change it.
    assert friend_client.get(reverse("trips:item_edit", args=[trip.pk, item.pk])).status_code == 200
    friend_client.post(
        reverse("trips:item_done", args=[trip.pk, item.pk]), {"version": item.version, "done": "1"}
    )
    item.refresh_from_db()
    assert item.status == ItineraryItem.Status.DONE
    friend_client.post(
        reverse("trips:stop_add", args=[trip.pk]),
        {
            "city_name": "Porto",
            "country": "Portugal",
            "starts_on": "2027-05-04",
            "ends_on": "2027-05-06",
        },
    )
    assert trip.stops.count() == 2
    assert ItineraryItem.objects.filter(trip=trip).count() == 1


def test_the_owner_removes_someone_and_they_lose_access(
    owner_client, friend_client, trip, other_user
):
    friend_client.post(link_of(owner_client, trip))
    member = TripMember.objects.get(user=other_user, left_at__isnull=True)

    owner_client.post(reverse("trips:member_remove", args=[trip.pk, member.pk]))

    assert friend_client.get(reverse("trips:detail", args=[trip.pk])).status_code == 404
    assert snapshot.build(other_user)["trips"] == []


def test_the_owner_cannot_be_removed_but_members_remove_others(
    owner_client, friend_client, trip, user
):
    friend_client.post(link_of(owner_client, trip))
    owner = TripMember.objects.get(user=user)
    third = TripMember.objects.create(
        trip=trip, user=make_user("Third"), role=TripMember.Role.EDITOR
    )

    friend_client.post(reverse("trips:member_remove", args=[trip.pk, owner.pk]))
    owner_client.post(reverse("trips:member_remove", args=[trip.pk, owner.pk]))
    owner.refresh_from_db()
    assert owner.left_at is None

    friend_client.post(reverse("trips:member_remove", args=[trip.pk, third.pk]))
    third.refresh_from_db()
    assert third.left_at is not None


def test_a_member_leaves_and_can_join_again(owner_client, friend_client, trip, other_user):
    url = link_of(owner_client, trip)
    friend_client.post(url)

    response = friend_client.post(reverse("trips:leave", args=[trip.pk]))

    assert response["Location"] == reverse("trips:list")
    assert not TripMember.objects.filter(user=other_user, left_at__isnull=True).exists()
    friend_client.post(url)
    assert TripMember.objects.filter(user=other_user, left_at__isnull=True).count() == 1


def test_the_owner_cannot_leave(owner_client, trip, user):
    owner_client.post(reverse("trips:leave", args=[trip.pk]))

    assert TripMember.objects.get(user=user).left_at is None


def test_a_third_person_joins_too(owner_client, friend_client, trip):
    from django.test import Client

    url = link_of(owner_client, trip)
    friend_client.post(url)
    third = Client()
    third.force_login(make_user("Third"))
    third.post(url)

    assert trip.members.filter(left_at__isnull=True).count() == 3
