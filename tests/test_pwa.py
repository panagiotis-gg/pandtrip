import json
import re
import struct
from pathlib import Path

import polib
import pytest
from django.conf import settings
from django.urls import reverse

BASE_DIR = Path(settings.BASE_DIR)


def test_manifest_describes_an_installable_app(client, db):
    response = client.get(reverse("manifest"))
    manifest = json.loads(response.content)

    assert response["Content-Type"] == "application/manifest+json"
    assert manifest["display"] == "standalone"
    # The installed app opens on the travel-day screen, which works without a connection.
    assert manifest["start_url"] == "/today/"
    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert {"192x192", "512x512"} <= sizes
    assert any(icon.get("purpose") == "maskable" for icon in manifest["icons"])


def test_manifest_name_follows_the_language(client, db):
    response = client.get(reverse("manifest"), headers={"accept-language": "el"})

    assert json.loads(response.content)["name"] == "Ταξίδια"


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("icon-maskable-512.png", 512),
        ("apple-touch-icon.png", 180),
    ],
)
def test_icons_are_real_pngs_of_the_declared_size(name, size):
    data = (BASE_DIR / "static" / "icons" / name).read_bytes()

    assert data.startswith(b"\x89PNG")
    assert struct.unpack(">II", data[16:24]) == (size, size)


def test_service_worker_is_served_from_the_root_and_not_cached_by_the_browser(client, db):
    response = client.get("/sw.js")

    assert response.status_code == 200
    assert "javascript" in response["Content-Type"]
    assert response["Cache-Control"] == "no-cache"


def test_service_worker_stores_only_static_files_and_two_empty_pages(client, db):
    script = client.get("/sw.js").content.decode()

    # The writes to the cache: the fixed list on install, the empty shell pages (Today and
    # the map), and static files.
    writes = re.findall(r"cache\.(?:add|addAll|put)\(([^,)]*)", script)
    assert writes == ["PRECACHE", "path", "request"]
    assert 'SHELL_URLS = [TODAY_URL, "/map/"]' in script
    precached = script[script.index("const PRECACHE") : script.index("];")]
    assert all(
        "/static/" in line or "OFFLINE_URL" in line
        for line in precached.splitlines()[1:]
        if line.strip()
    )
    assert script.index('url.pathname.startsWith("/static/")') < script.rindex("cache.put(")
    assert 'request.method !== "GET"' in script
    # A login redirect is never kept as the Today page.
    assert "response.ok && !response.redirected" in script


def test_the_today_page_holds_no_user_data(owner_client, user, trip):
    content = owner_client.get(reverse("travel:today")).content.decode()

    assert user.email not in content
    assert trip.name not in content
    assert "Lisbon" not in content


def test_service_worker_treats_a_server_outage_as_offline(client, db):
    assert "response.status >= 500" in client.get("/sw.js").content.decode()


def test_service_worker_starting_up_does_not_hold_up_page_loads(client, db):
    script = client.get("/sw.js").content.decode()

    assert "navigationPreload?.enable()" in script
    assert "event.preloadResponse" in script


def test_pages_link_the_manifest_and_register_the_service_worker(client, db):
    content = client.get(reverse("accounts:login")).content.decode()

    assert 'rel="manifest"' in content
    assert 'rel="apple-touch-icon"' in content
    assert "js/app.js" in content
    assert "/sw.js" in (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")


def test_offline_page_works_anonymously_and_holds_no_user_data(owner_client, user):
    response = owner_client.get(reverse("offline"))
    content = response.content.decode()

    assert response.status_code == 200
    assert user.display_name not in content
    assert user.email not in content
    assert "csrfmiddlewaretoken" not in content


def test_greek_is_the_default_language(client, db):
    content = client.get(reverse("accounts:login")).content.decode()

    assert '<html lang="el" ' in content
    assert "Ταξίδια" in content


def test_a_signed_in_user_sees_their_saved_language(owner_client):
    content = owner_client.get(
        reverse("accounts:profile"), headers={"accept-language": "el"}
    ).content.decode()

    assert '<html lang="en" ' in content


def test_location_is_allowed_for_this_site_only(client, db):
    policy = client.get(reverse("accounts:login"))["Permissions-Policy"]

    assert "geolocation=(self)" in policy
    assert "camera=()" in policy


def source_messages():
    """Every string the app marks for translation, found by scanning the source."""
    found = set()
    for path in (BASE_DIR / "templates").rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            found |= set(re.findall(r"""{% translate ["'](.+?)["'] %}""", text))
            for block in re.findall(r"{% blocktranslate[^%]*%}(.+?){% endblocktranslate %}", text):
                singular = block.split("{% plural %}")[0]
                # Django stores a literal % as %% in the message, next to its %(name)s placeholders.
                found.add(re.sub(r"{{ (\w+) }}", r"%(\1)s", singular.replace("%", "%%")))
    for path in (BASE_DIR / "apps").rglob("*.py"):
        if "migrations" not in path.parts:
            text = path.read_text(encoding="utf-8")
            found |= set(
                re.findall(r"""(?:\b_|gettext_noop|gettext_lazy)\(\s*"(.+?)"\s*\)""", text)
            )
    return found


def test_every_message_in_the_source_has_a_greek_translation():
    po = polib.pofile(str(Path(settings.LOCALE_PATHS[0]) / "el" / "LC_MESSAGES" / "django.po"))
    translated = {entry.msgid for entry in po if entry.msgstr or entry.msgstr_plural}

    assert source_messages() - translated == set()


def test_compiled_translations_are_up_to_date():
    po_path = Path(settings.LOCALE_PATHS[0]) / "el" / "LC_MESSAGES" / "django.po"
    compiled = {
        entry.msgid: entry.msgstr for entry in polib.mofile(str(po_path.with_suffix(".mo")))
    }

    assert compiled == {entry.msgid: entry.msgstr for entry in polib.pofile(str(po_path))}


def test_the_offline_cache_is_named_after_the_files_it_keeps(client, db):
    script = client.get("/sw.js").content.decode()

    assert re.search(r'const CACHE = "static-[0-9a-f]{12}";', script)
    assert '"/static/js/today.js",' in script


def test_the_panda_loader_is_on_every_page_and_cached_offline(owner_client):
    from apps.core.views import OFFLINE_FILES

    page = owner_client.get(reverse("trips:list")).content.decode()

    assert 'class="app-loader"' in page
    assert "icons/favicon-64.png" in page
    # The loader draws the icon from the stylesheet, so the icon must be kept for offline use.
    assert "icons/icon-192.png" in OFFLINE_FILES
