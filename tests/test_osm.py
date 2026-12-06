import json
import urllib.error
from unittest.mock import patch

import pytest
from django.core.cache import cache

from apps.places import osm
from apps.places.models import Category

from .places_data import MUSEUM, PASTEIS


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()
    yield
    cache.clear()


def test_a_result_is_read_into_names_address_hours_and_category():
    found = osm.parse(PASTEIS)

    assert (found.osm_type, found.osm_id) == ("node", 1234567)
    assert found.name_el == "Πατίσερι του Μπελέμ"
    assert found.category == Category.EAT
    assert found.address == "Rua de Belém 84, 1300-085"
    assert (found.locality, found.country) == ("Lisboa", "Portugal")
    assert found.opening_hours == "Mo-Su 08:00-23:00"
    assert found.website == "https://pasteisdebelem.pt"


def test_a_website_that_is_not_a_web_address_is_dropped():
    assert osm.parse(MUSEUM).website == ""


@pytest.mark.parametrize(
    ("osm_class", "osm_type", "category"),
    [
        ("tourism", "museum", Category.MUSEUM),
        ("amenity", "cafe", Category.EAT),
        ("shop", "clothes", Category.SHOP),
        ("leisure", "park", Category.NATURE),
        ("historic", "monument", Category.SEE),
        ("amenity", "place_of_worship", Category.SEE),
        ("highway", "bus_stop", Category.OTHER),
    ],
)
def test_map_categories_become_the_app_s_categories(osm_class, osm_type, category):
    assert osm.category_for(osm_class, osm_type) == category


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def read(self, *args):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_search_identifies_itself_asks_in_the_user_s_language_and_includes_the_city(settings):
    settings.NOMINATIM_USER_AGENT = "test-agent/1.0"
    with (
        patch("apps.places.osm.urllib.request.urlopen") as urlopen,
        patch("apps.places.osm._wait_for_turn"),
    ):
        urlopen.return_value = FakeResponse([PASTEIS])
        results = osm.search("pasteis", near="Lisboa", language="el")

    request = urlopen.call_args.args[0]
    assert request.get_header("User-agent") == "test-agent/1.0"
    assert request.get_header("Accept-language") == "el"
    assert "q=pasteis%2C+Lisboa" in request.full_url
    assert [r.osm_id for r in results] == [1234567]


def test_the_same_search_is_answered_from_the_cache():
    with (
        patch("apps.places.osm.urllib.request.urlopen") as urlopen,
        patch("apps.places.osm._wait_for_turn"),
    ):
        urlopen.return_value = FakeResponse([PASTEIS])
        osm.search("pasteis", near="Lisboa")
        osm.search("Pasteis", near="Lisboa")

    assert urlopen.call_count == 1


def test_a_failed_search_reports_unavailable_and_is_not_cached():
    with (
        patch("apps.places.osm.urllib.request.urlopen") as urlopen,
        patch("apps.places.osm._wait_for_turn"),
    ):
        urlopen.side_effect = urllib.error.URLError("down")
        with pytest.raises(osm.SearchUnavailable):
            osm.search("pasteis")
        urlopen.side_effect = None
        urlopen.return_value = FakeResponse([PASTEIS])
        assert len(osm.search("pasteis")) == 1


def test_a_result_that_cannot_be_read_is_skipped():
    broken = {"osm_type": "node"}
    with (
        patch("apps.places.osm.urllib.request.urlopen") as urlopen,
        patch("apps.places.osm._wait_for_turn"),
    ):
        urlopen.return_value = FakeResponse([broken, MUSEUM])
        results = osm.search("museum")

    assert [r.osm_id for r in results] == [7654321]


def test_a_non_web_service_address_is_refused(settings):
    settings.NOMINATIM_URL = "file:///etc"

    with pytest.raises(osm.SearchUnavailable):
        osm.search("anything")


def test_requests_are_spaced_a_second_apart():
    with patch("apps.places.osm.time") as clock:
        clock.monotonic.side_effect = [100.0, 100.0, 100.2, 101.0]
        osm._last_request = 0.0
        osm._wait_for_turn()
        osm._wait_for_turn()

    clock.sleep.assert_called_once()
    assert clock.sleep.call_args.args[0] == pytest.approx(0.8)


def test_an_empty_search_asks_nothing():
    with patch("apps.places.osm._fetch") as fetch:
        assert osm.search("  ", near=" ") == []
    fetch.assert_not_called()
