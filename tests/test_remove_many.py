"""Removing several saved places at once from the list."""

from datetime import date, time

import pytest
from django.urls import reverse

from apps.changelog.models import ChangeLog
from apps.places import services
from apps.places.models import SavedPlace
from apps.trips import itinerary

pytestmark = pytest.mark.django_db


def place(user, name):
    return services.add_own_place(
        user,
        name=name,
        category="eat",
        locality="Lisbon",
        country="",
        address="",
        note="",
        lat=38.71,
        lon=-9.14,
    )


def test_the_list_offers_choosing_several(owner_client, user):
    first = place(user, "Café one")

    page = owner_client.get(reverse("places:list")).content.decode()

    assert "data-select-start" in page
    assert f'name="ids" value="{first.pk}" form="remove-many"' in page
    assert reverse("places:remove_many") in page


def test_the_chosen_places_are_removed_and_the_list_kept(owner_client, user):
    one, two, kept = place(user, "One"), place(user, "Two"), place(user, "Kept")

    response = owner_client.post(
        reverse("places:remove_many"),
        {"ids": [one.pk, two.pk], "status": "open", "city": "Lisbon", "q": "o"},
    )

    assert list(SavedPlace.objects.all()) == [kept]
    assert response["Location"] == reverse("places:list") + "?status=open&city=Lisbon&q=o"
    assert ChangeLog.objects.filter(action=ChangeLog.Action.DELETE).count() == 2
    page = owner_client.get(response["Location"]).content.decode()
    assert "2 places removed." in page


def test_someone_else_s_places_are_left_alone(owner_client, user, other_user):
    mine, theirs = place(user, "Mine"), place(other_user, "Theirs")

    owner_client.post(reverse("places:remove_many"), {"ids": [mine.pk, theirs.pk, "x", "1 OR 1"]})

    assert list(SavedPlace.objects.all()) == [theirs]


def test_nothing_chosen_changes_nothing(owner_client, user):
    place(user, "Mine")

    response = owner_client.post(reverse("places:remove_many"))

    assert response["Location"] == reverse("places:list")
    assert SavedPlace.objects.count() == 1


def test_planned_stops_stay_on_their_days(owner_client, user, trip):
    cafe = place(user, "Café")
    item = itinerary.add_item(
        user, trip, date=date(2027, 5, 2), starts_at=time(10), ends_at=time(11), saved_place=cafe
    )

    owner_client.post(reverse("places:remove_many"), {"ids": [cafe.pk]})

    item.refresh_from_db()
    assert item.saved_place is None
    assert item.place == cafe.place


def test_it_needs_a_sign_in(client):
    response = client.post(reverse("places:remove_many"))

    assert response["Location"].startswith(reverse("accounts:login"))


def test_it_only_takes_a_post(owner_client):
    assert owner_client.get(reverse("places:remove_many")).status_code == 405


def test_many_places_go_in_a_few_queries(user, django_assert_max_num_queries):
    """One by one, a few hundred ran past the server's time limit: "no connection"."""
    chosen = [place(user, f"Place {number}") for number in range(30)]

    with django_assert_max_num_queries(12):
        removed = services.remove_many(user, [saved.pk for saved in chosen])

    assert removed == 30
    assert ChangeLog.objects.filter(action=ChangeLog.Action.DELETE).count() == 30
