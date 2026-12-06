import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError

from .conftest import PASSWORD


@pytest.mark.django_db
def test_email_is_stored_lowercase_so_one_address_has_one_account():
    User = get_user_model()
    User.objects.create_user(" Maria@Example.com ", PASSWORD, display_name="Maria")

    with pytest.raises(IntegrityError):
        User.objects.create_user("maria@example.COM", PASSWORD, display_name="Maria again")


@pytest.mark.django_db
def test_login_by_email_ignores_case():
    User = get_user_model()
    user = User.objects.create_user("nikos@example.com", PASSWORD, display_name="Nikos")

    assert User.objects.get_by_natural_key("NIKOS@example.com") == user


@pytest.mark.django_db
def test_superusers_count_as_verified():
    admin = get_user_model().objects.create_superuser(
        "admin@example.com", PASSWORD, display_name="Admin"
    )

    assert admin.email_verified_at is not None
    assert admin.is_staff


@pytest.mark.django_db
def test_greek_is_the_default_language_for_new_accounts():
    user = get_user_model().objects.create_user("a@example.com", PASSWORD, display_name="A")

    assert user.locale == "el"
