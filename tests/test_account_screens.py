import pytest
from django.urls import reverse

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def test_logging_in_by_email_ignores_case(client, user):
    response = client.post(
        reverse("accounts:login"), {"username": "OWNER@example.com", "password": PASSWORD}
    )

    assert response.status_code == 302
    assert client.get(reverse("trips:list")).status_code == 200


def test_a_wrong_password_does_not_log_in(client, user):
    client.post(reverse("accounts:login"), {"username": user.email, "password": "wrong-one-123"})

    assert client.get(reverse("trips:list")).status_code == 302


def test_five_failed_logins_lock_the_account_for_a_while(client, user):
    for _ in range(5):
        client.post(reverse("accounts:login"), {"username": user.email, "password": "nope-12345"})

    response = client.post(
        reverse("accounts:login"), {"username": user.email, "password": PASSWORD}
    )

    assert response.status_code == 429
    # Signed-out pages are in Greek unless the browser asks for English.
    assert "Πάρα πολλές αποτυχημένες προσπάθειες" in response.content.decode()


def test_changing_the_language_in_the_profile(owner_client, user):
    response = owner_client.post(
        reverse("accounts:profile"), {"display_name": "Owner", "locale": "el"}, follow=True
    )

    user.refresh_from_db()
    assert user.locale == "el"
    assert "Το προφίλ σας αποθηκεύτηκε." in response.content.decode()


def test_changing_the_password(owner_client, user):
    new_password = "another-horse-battery-7"
    owner_client.post(
        reverse("accounts:password_change"),
        {"old_password": PASSWORD, "new_password1": new_password, "new_password2": new_password},
    )

    user.refresh_from_db()
    assert user.check_password(new_password)


def test_logging_out(owner_client):
    response = owner_client.post(reverse("accounts:logout"))

    assert response["Location"] == reverse("accounts:login")
    assert owner_client.get(reverse("trips:list")).status_code == 302


def test_signed_in_pages_show_the_tab_bar(owner_client):
    content = owner_client.get(reverse("trips:list")).content.decode()

    assert 'class="app-tabs"' in content
    assert reverse("accounts:profile") in content
