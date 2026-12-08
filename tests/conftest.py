from datetime import date
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.trips import services
from apps.trips.models import TripMember

PASSWORD = "correct-horse-battery-9"


@pytest.fixture(autouse=True)
def no_wikidata_names():
    """Tests never reach Wikidata for names; the ones about names give their own answers."""
    with patch("apps.places.wiki._fetch_labels", return_value={}):
        yield


def make_user(name):
    return get_user_model().objects.create_user(
        f"{name.lower()}@example.com",
        PASSWORD,
        display_name=name,
        locale="en",
        email_verified_at=timezone.now(),
    )


@pytest.fixture
def user(db):
    return make_user("Owner")


@pytest.fixture
def other_user(db):
    return make_user("Other")


@pytest.fixture
def owner_client(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def make_trip(user):
    def make(owner=None, **overrides):
        fields = {
            "name": "Lisbon weekend",
            "city_name": "Lisbon",
            "country": "Portugal",
            "starts_on": date(2027, 5, 1),
            "ends_on": date(2027, 5, 4),
            "language": "en",
        }
        return services.create_trip(owner or user, **{**fields, **overrides})

    return make


@pytest.fixture
def trip(make_trip):
    return make_trip()


@pytest.fixture
def add_member(trip):
    """Adds someone to the trip directly, without the invitation link."""

    def add(person, role):
        return TripMember.objects.create(trip=trip, user=person, role=role)

    return add
