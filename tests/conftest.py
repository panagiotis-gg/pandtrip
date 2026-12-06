import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

PASSWORD = "correct-horse-battery-9"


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
def owner_client(client, user):
    client.force_login(user)
    return client
