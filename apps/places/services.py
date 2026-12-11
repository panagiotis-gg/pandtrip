"""Every change to places and saved places goes through here."""

import re

from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import record, snapshot

from . import wiki
from .models import Category, Place, SavedPlace

SAVED_FIELDS = ["status", "must_see", "category", "note", "tags"]
# People choose these themselves. "Scheduled" follows from the itinerary (M4).
CHOOSABLE_STATUSES = (
    SavedPlace.Status.WANT,
    SavedPlace.Status.VISITED,
    SavedPlace.Status.DISMISSED,
)


class PlaceError(Exception):
    pass


class StaleEdit(PlaceError):
    pass


def clean_tags(text):
    """Comma-separated words, trimmed, without repeats, in the order typed."""
    tags = []
    for tag in (text or "").split(","):
        tag = " ".join(tag.split())[:50]
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    return tags


def _place_from_osm(found):
    """The shared place for an OpenStreetMap object, refreshed with what the map says now."""
    [found] = wiki.with_names([found])
    fields = {
        "name": found.name[:200],
        "category": found.category,
        "lat": found.lat,
        "lon": found.lon,
        "address": found.address[:300],
        "locality": found.locality[:100],
        "country": found.country[:100],
        "opening_hours": found.opening_hours,
        "website": found.website,
        "source": Place.Source.OSM,
        "refreshed_at": timezone.now(),
    }
    # Names and Wikipedia links only ever get added: a result without them doesn't erase them.
    if found.name_el:
        fields["name_el"] = found.name_el[:200]
    if found.name_en:
        fields["name_en"] = found.name_en[:200]
    if found.wikidata:
        fields["wikidata"] = found.wikidata
    if found.wikipedia:
        fields["wikipedia"] = found.wikipedia
    place, _created = Place.objects.update_or_create(
        osm_type=found.osm_type, osm_id=found.osm_id, defaults=fields
    )
    return place


def _save(user, place, *, category):
    existing = SavedPlace.objects.filter(user=user, place=place).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            saved = SavedPlace.objects.create(user=user, place=place, category=category)
    except IntegrityError:
        # Saved twice at once, such as a double tap: the other request made it.
        return SavedPlace.objects.get(user=user, place=place), False
    record(
        actor=user,
        entity=saved,
        action=ChangeLog.Action.CREATE,
        after=snapshot(saved, SAVED_FIELDS),
    )
    return saved, True


@transaction.atomic
def save_copy(user, other):
    """Someone else's saved place, now on this person's own list too, without their note."""
    return _save(user, other.place, category=other.category)


@transaction.atomic
def save_from_osm(user, found):
    """Save a search result. Saving one already on the list returns it unchanged."""
    place = _place_from_osm(found)
    return _save(user, place, category=place.category)


@transaction.atomic
def save_sight(user, sight, *, locality):
    """Save a sight suggested from Wikipedia. A place the app already knows by the same Wikidata
    id, such as one from the map, is reused."""
    place = Place.objects.filter(wikidata=sight.wikidata).first()
    if place is None:
        place = Place.objects.create(
            name=sight.title,
            name_el=sight.title if sight.lang == "el" else "",
            name_en=sight.title if sight.lang == "en" else "",
            category=Category.SEE,
            lat=sight.lat,
            lon=sight.lon,
            locality=locality[:100],
            source=Place.Source.WIKIPEDIA,
            wikidata=sight.wikidata,
            wikipedia=f"{sight.lang}:{sight.title}"[:300],
        )
    return _save(user, place, category=place.category)


@transaction.atomic
def save_suggested(
    user, *, name, category, lat, lon, address, locality, country, website, wikidata, note
):
    """Save a place suggested for a plan. One the app already knows by its Wikidata id, such as
    one from the map, is reused; otherwise it's added with the suggestion's position."""
    place = Place.objects.filter(wikidata=wikidata).first() if wikidata else None
    if place is None:
        place = Place.objects.create(
            name=name.strip()[:200],
            category=category,
            lat=lat,
            lon=lon,
            address=address.strip()[:300],
            locality=locality.strip()[:100],
            country=country.strip()[:100],
            website=website if website.startswith(("https://", "http://")) else "",
            wikidata=wikidata,
            source=Place.Source.WIKIVOYAGE,
        )
    saved, created = _save(user, place, category=category)
    if created and note.strip():
        saved.note = note.strip()
        saved.save(update_fields=["note"])
    return saved


@transaction.atomic
def add_own_place(user, *, name, category, locality, country, address, note, lat=None, lon=None):
    place = Place.objects.create(
        name=name.strip(),
        category=category,
        locality=locality.strip(),
        country=country.strip(),
        address=address.strip(),
        lat=lat,
        lon=lon,
        source=Place.Source.OWN,
    )
    saved, _created = _save(user, place, category=category)
    if note.strip():
        saved.note = note.strip()
        saved.save(update_fields=["note"])
    return saved


@transaction.atomic
def save_import(user, *, found, name, note, list_name, google_url, lat, lon, address, import_key):
    """Save one entry from a Google Maps list: as the map's place when matched, otherwise as it
    came. Returns (saved place, created). A place already on the list is left as it was."""
    if found is not None:
        place = _place_from_osm(found)
        if google_url and not place.google_maps_url:
            place.google_maps_url = google_url
            place.save(update_fields=["google_maps_url"])
    else:
        place = Place.objects.create(
            name=(name or _("Saved pin"))[:200],
            category=Category.OTHER,
            lat=lat,
            lon=lon,
            address=address[:300],
            google_maps_url=google_url,
            source=Place.Source.GOOGLE,
        )
    saved, created = _save(user, place, category=place.category)
    if created:
        saved.note = note.strip()
        saved.tags = clean_tags(list_name)
        saved.import_key = import_key
        saved.save(update_fields=["note", "tags", "import_key"])
    return saved, created


def _forget_legs(place):
    """Travel times to and from a place were worked out for where it was; work them out again."""
    from apps.trips.models import ItineraryItem

    ItineraryItem.objects.filter(models.Q(place=place) | models.Q(leg_from=place)).update(
        leg_from=None, leg_mode="", leg_minutes=None, leg_metres=None, leg_source=""
    )


@transaction.atomic
def rehome(saved, found, *, google_url=""):
    """Point a saved place kept from Google Maps at the map's own place, once it's been found.

    The person's status, note and tags stay; stops planned with it follow. If the map's place is
    already on their list, the two become one. Returns the saved place that remains.
    """
    from apps.trips.models import ItineraryItem

    saved = SavedPlace.objects.select_for_update().select_related("place").get(pk=saved.pk)
    old = saved.place
    place = _place_from_osm(found)
    if google_url and not place.google_maps_url:
        place.google_maps_url = google_url
        place.save(update_fields=["google_maps_url"])
    if place.pk == old.pk:
        return saved
    before = snapshot(saved, SAVED_FIELDS)
    _forget_legs(old)
    existing = SavedPlace.objects.filter(user=saved.user, place=place).first()
    if existing is not None:
        ItineraryItem.objects.filter(saved_place=saved).update(saved_place=existing, place=place)
        record(
            actor=saved.user,
            entity=saved,
            action=ChangeLog.Action.DELETE,
            before=before,
        )
        saved.delete()
        result = existing
    else:
        saved.place = place
        if saved.category == Category.OTHER:
            saved.category = place.category
        saved.version += 1
        saved.save()
        ItineraryItem.objects.filter(saved_place=saved).update(place=place)
        record(
            actor=saved.user,
            entity=saved,
            action=ChangeLog.Action.UPDATE,
            before=before,
            after=snapshot(saved, SAVED_FIELDS),
        )
        result = saved
    # An entry kept from Google or added by hand goes when nothing uses it any more.
    if (
        old.source in EDITABLE_SOURCES
        and not old.saves.exists()
        and not ItineraryItem.objects.filter(place=old).exists()
    ):
        old.delete()
    return result


# Places the map doesn't know, whose position and city the person may set themselves. Places from
# the map are shared and keep the map's position; "find on the map" replaces them instead.
EDITABLE_SOURCES = ("google", "own")
COORDINATES = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def can_set_position(saved):
    place = saved.place
    return place.source in EDITABLE_SOURCES and not place.saves.exclude(pk=saved.pk).exists()


def parse_coordinates(text):
    """(lat, lon) from "37.9715, 23.7257", or from a Google Maps link that holds them, even with
    other text around it. Short links must already be expanded (see maplinks.expand)."""
    text = (text or "").strip()
    match = COORDINATES.match(text)
    if match:
        lat, lon = float(match.group(1)), float(match.group(2))
    else:
        from apps.imports.takeout import coordinates_from_url

        from .maplinks import find_link

        link = find_link(text)
        found = coordinates_from_url(link) if link else None
        if found is None:
            raise PlaceError(
                _("Write the position as two numbers, such as 37.9715, 23.7257, or paste a link.")
                if not link
                else _(
                    "That link doesn't say where the place is. In Google Maps, open the place and "
                    "use Share → Copy link, or touch and hold the spot and copy the numbers."
                )
            )
        lat, lon = found
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == (0, 0):
        raise PlaceError(_("That position isn't on the map."))
    return round(lat, 6), round(lon, 6)


@transaction.atomic
def set_position(user, saved, *, version, coordinates, locality):
    """Give a place kept from Google Maps or added by hand its position and city, so it appears in
    "near me", the suggestions and the city filter."""
    saved = _locked(user, saved, version)
    if not can_set_position(saved):
        raise PlaceError(_("This place comes from the map, which already gives its position."))
    lat, lon = parse_coordinates(coordinates) if coordinates.strip() else (None, None)
    place = Place.objects.select_for_update().get(pk=saved.place_id)
    before = {"lat": place.lat, "lon": place.lon, "locality": place.locality}
    place.lat, place.lon = lat, lon
    place.locality = locality.strip()[:100]
    place.save()
    _forget_legs(place)
    saved.version += 1
    saved.save()
    record(
        actor=user,
        entity=place,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after={"lat": lat, "lon": lon, "locality": place.locality},
    )
    return saved


def _locked(user, saved, version):
    current = SavedPlace.objects.select_for_update().get(pk=saved.pk)
    if current.user_id != user.pk:
        raise PlaceError(_("This place isn't on your list."))
    if current.version != version:
        raise StaleEdit(_("Someone changed this in the meantime. Please check it and try again."))
    return current


def _changed(user, saved, before):
    saved.version += 1
    saved.save()
    record(
        actor=user,
        entity=saved,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after=snapshot(saved, SAVED_FIELDS),
    )
    return saved


@transaction.atomic
def set_status(user, saved, *, version, status):
    if status not in CHOOSABLE_STATUSES:
        raise PlaceError(_("That status can't be chosen here."))
    saved = _locked(user, saved, version)
    before = snapshot(saved, SAVED_FIELDS)
    saved.status = status
    return _changed(user, saved, before)


@transaction.atomic
def set_shared_status(actor, saved, *, version, status):
    """Someone on a trip marks a place another member shared with it. The trips app checks they
    may see it; the change shows for its owner too, so the whole group knows it's been visited."""
    if status not in (SavedPlace.Status.WANT, SavedPlace.Status.VISITED):
        raise PlaceError(_("That status can't be chosen here."))
    current = SavedPlace.objects.select_for_update().get(pk=saved.pk)
    if current.version != version:
        raise StaleEdit(_("Someone changed this in the meantime. Please check it and try again."))
    before = snapshot(current, SAVED_FIELDS)
    current.status = status
    return _changed(actor, current, before)


@transaction.atomic
def follow_plan(saved, *, event, still_planned=False):
    """Keep a saved place's status in step with the trip plan, so nothing slips off the list.

    "scheduled": put in a day's plan. "done": visited. "undone": the visit was un-ticked.
    "unscheduled": taken out of the plan, which sends it back to want unless it's planned elsewhere.
    """
    saved = SavedPlace.objects.select_for_update().get(pk=saved.pk)
    status = saved.status
    Status = SavedPlace.Status
    if event == "scheduled" and status == Status.WANT:
        status = Status.SCHEDULED
    elif event == "done":
        status = Status.VISITED
    elif event == "undone" and status == Status.VISITED:
        status = Status.SCHEDULED
    elif event == "unscheduled" and status == Status.SCHEDULED and not still_planned:
        status = Status.WANT
    if status == saved.status:
        return saved
    before = snapshot(saved, SAVED_FIELDS)
    saved.status = status
    return _changed(saved.user, saved, before)


@transaction.atomic
def set_note(user, saved, *, version, note):
    saved = _locked(user, saved, version)
    before = snapshot(saved, SAVED_FIELDS)
    saved.note = note.strip()
    return _changed(user, saved, before)


@transaction.atomic
def update_details(user, saved, *, version, category, must_see, note, tags):
    saved = _locked(user, saved, version)
    before = snapshot(saved, SAVED_FIELDS)
    saved.category = category
    saved.must_see = must_see
    saved.note = note.strip()
    saved.tags = clean_tags(tags)
    return _changed(user, saved, before)


@transaction.atomic
def remove(user, saved, *, version):
    saved = _locked(user, saved, version)
    record(
        actor=user,
        entity=saved,
        action=ChangeLog.Action.DELETE,
        before=snapshot(saved, SAVED_FIELDS),
    )
    saved.delete()


MAX_REMOVED_AT_ONCE = 500


@transaction.atomic
def remove_many(user, ids):
    """Remove several of the person's places at once. Ids that aren't theirs are ignored, and
    planned stops keep their place on the day, as when removing one. Returns how many went."""
    wanted = list(ids)[:MAX_REMOVED_AT_ONCE]
    chosen = list(SavedPlace.objects.select_for_update().filter(user=user, pk__in=wanted))
    # One insert for all the history rows: one at a time, a few hundred took longer than the
    # server waits on a request, and the phone saw the connection drop.
    ChangeLog.objects.bulk_create(
        ChangeLog(
            actor=user,
            entity_type=saved._meta.label_lower,
            entity_id=saved.pk,
            action=ChangeLog.Action.DELETE,
            before=snapshot(saved, SAVED_FIELDS),
        )
        for saved in chosen
    )
    SavedPlace.objects.filter(pk__in=[saved.pk for saved in chosen]).delete()
    return len(chosen)
