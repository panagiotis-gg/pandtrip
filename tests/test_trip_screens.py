from datetime import date

import pytest
from django.urls import reverse

from apps.trips import selectors
from apps.trips.models import TripMember

pytestmark = pytest.mark.django_db


def test_trip_screens_need_a_login(client, trip):
    for url in (reverse("trips:list"), reverse("trips:detail", args=[trip.pk])):
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"].startswith(reverse("accounts:login"))


def test_the_home_page_sends_people_to_their_trips_or_to_log_in(client, user):
    assert client.get("/")["Location"] == reverse("accounts:login")

    client.force_login(user)
    assert client.get("/")["Location"] == reverse("trips:list")


def test_creating_a_trip_from_the_form(owner_client, user):
    response = owner_client.post(
        reverse("trips:new"),
        {
            "name": "Rome",
            "city_name": "Rome",
            "country": "Italy",
            "starts_on": "2027-03-10",
            "ends_on": "2027-03-14",
        },
    )

    trip = selectors.trips_for(user).get()
    assert response["Location"] == reverse("trips:detail", args=[trip.pk])
    assert (trip.starts_on, trip.ends_on) == (date(2027, 3, 10), date(2027, 3, 14))


def test_the_form_explains_dates_in_the_wrong_order(owner_client, user):
    response = owner_client.post(
        reverse("trips:new"),
        {
            "name": "Rome",
            "city_name": "Rome",
            "starts_on": "2027-03-14",
            "ends_on": "2027-03-10",
        },
    )

    assert response.status_code == 200
    assert "The end date can&#x27;t be before the start date." in response.content.decode()
    assert not selectors.trips_for(user).exists()


def test_the_list_shows_my_trips_only(owner_client, trip, make_trip, other_user):
    make_trip(owner=other_user, name="Someone else's trip")

    content = owner_client.get(reverse("trips:list")).content.decode()

    assert "Lisbon weekend" in content
    assert "Someone else" not in content


def test_someone_else_s_trip_looks_like_it_does_not_exist(client, other_user, trip):
    client.force_login(other_user)

    for name in ("detail", "rename", "delete", "stop_add"):
        assert client.get(reverse(f"trips:{name}", args=[trip.pk])).status_code == 404


def test_a_viewer_sees_the_trip_but_no_editing_links(client, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.VIEWER)
    client.force_login(other_user)

    response = client.get(reverse("trips:detail", args=[trip.pk]))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Lisbon" in content
    assert reverse("trips:rename", args=[trip.pk]) not in content
    assert reverse("trips:stop_add", args=[trip.pk]) not in content
    assert client.get(reverse("trips:rename", args=[trip.pk])).status_code == 403


def test_renaming_from_a_stale_page_shows_a_message_instead_of_overwriting(owner_client, trip):
    url = reverse("trips:rename", args=[trip.pk])
    owner_client.post(url, {"name": "First", "version": 1})

    response = owner_client.post(url, {"name": "Second", "version": 1})

    assert "Someone changed this in the meantime" in response.content.decode()
    trip.refresh_from_db()
    assert trip.name == "First"


def test_adding_editing_and_removing_a_city(owner_client, trip):
    owner_client.post(
        reverse("trips:stop_add", args=[trip.pk]),
        {
            "city_name": "Porto",
            "country": "Portugal",
            "starts_on": "2027-05-04",
            "ends_on": "2027-05-06",
        },
    )
    porto = trip.stops.get(city__name_en="Porto")

    owner_client.post(
        reverse("trips:stop_edit", args=[trip.pk, porto.pk]),
        {
            "city_name": "Porto",
            "country": "Portugal",
            "starts_on": "2027-05-04",
            "ends_on": "2027-05-08",
            "version": 1,
        },
    )
    porto.refresh_from_db()
    assert porto.ends_on == date(2027, 5, 8)

    owner_client.post(reverse("trips:stop_remove", args=[trip.pk, porto.pk]), {"version": 2})
    assert list(trip.stops.values_list("city__name_en", flat=True)) == ["Lisbon"]


def test_removing_the_last_city_explains_why_not(owner_client, trip):
    stop = trip.stops.get()

    response = owner_client.post(
        reverse("trips:stop_remove", args=[trip.pk, stop.pk]), {"version": 1}, follow=True
    )

    assert "A trip needs at least one city." in response.content.decode()


def test_deleting_a_trip_asks_first_then_hides_it(owner_client, user, trip):
    url = reverse("trips:delete", args=[trip.pk])
    assert "It disappears for everyone on the trip." in owner_client.get(url).content.decode()

    response = owner_client.post(url, {"version": 1})

    assert response["Location"] == reverse("trips:list")
    assert not selectors.trips_for(user).exists()


def test_everyone_on_the_trip_can_delete_it(client, other_user, trip, add_member):
    add_member(other_user, TripMember.Role.EDITOR)
    client.force_login(other_user)

    assert "Delete trip" in client.get(reverse("trips:tools", args=[trip.pk])).content.decode()
    response = client.post(reverse("trips:delete", args=[trip.pk]), {"version": 1})
    assert response["Location"] == reverse("trips:list")


def test_city_names_show_in_greek_for_greek_users(owner_client, user, make_trip):
    from apps.trips.models import City

    City.objects.create(name_el="Αθήνα", name_en="Athens", country="Greece")
    trip = make_trip(city_name="Athens", country="Greece")
    user.locale = "el"
    user.save()

    content = owner_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()

    assert "Αθήνα" in content


def test_the_trip_page_keeps_the_plan_and_moves_settings_to_their_own_page(owner_client, trip):
    page = owner_client.get(reverse("trips:detail", args=[trip.pk])).content.decode()
    tools_url = reverse("trips:tools", args=[trip.pk])

    assert tools_url in page
    assert "Invite people" not in page and "Delete trip" not in page

    tools = owner_client.get(tools_url).content.decode()
    assert "Invite people" in tools and "Delete trip" in tools and "People" in tools


def test_the_settings_page_is_only_for_people_on_the_trip(client, other_user, trip):
    client.force_login(other_user)

    assert client.get(reverse("trips:tools", args=[trip.pk])).status_code == 404
