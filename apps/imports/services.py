"""Importing Google Maps saved places: read the upload, match it bit by bit, then review.

Matching asks OpenStreetMap once per entry, and its policy allows one request a second, so a big
list takes minutes. There's no background worker on the free hosting, so the import page asks for
the next few entries again and again while it's open, and picks up where it left off if closed.
"""

import dataclasses
import hashlib
import re
import time

from django.db import models, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.places import osm
from apps.places import services as place_services
from apps.places.models import SavedPlace

from . import matching, takeout
from .models import ImportBatch, ImportRow

STEP_SECONDS = 8
STEP_ROWS = 10

READ_ERRORS = {
    "too-big": gettext_lazy(
        "The file is too big. Upload only the Saved and Maps (your places) parts."
    ),
    "too-many": gettext_lazy("The file has more than 2,000 places. Upload one list at a time."),
    "nothing-saved": gettext_lazy("No saved places were found in this archive."),
    "empty": gettext_lazy("No saved places were found in this file."),
    "bad-zip": gettext_lazy("This zip file couldn't be opened."),
    "not-a-list": gettext_lazy("This CSV file isn't a Google Maps list: it has no URL column."),
    "unknown-type": gettext_lazy(
        "Upload the Takeout zip, a list's CSV file, or Saved Places.json."
    ),
}


class ImportFailed(Exception):
    pass


class AlreadyImported(ImportFailed):
    def __init__(self, batch):
        super().__init__()
        self.batch = batch


def _read_error(code):
    return READ_ERRORS.get(code) or _("This file couldn't be read. Is it from Google Takeout?")


@transaction.atomic
def start_import(user, *, file_name, data, city_hint, language):
    file_hash = hashlib.sha256(data).hexdigest()
    # The same file again opens the earlier import, unless part of it couldn't be read then: the
    # reader may have learned since, and places already imported are skipped either way.
    earlier = ImportBatch.objects.filter(user=user, file_hash=file_hash, unreadable=0).first()
    if earlier is not None:
        raise AlreadyImported(earlier)
    try:
        reading = takeout.read_upload(file_name, data)
    except takeout.TakeoutError as error:
        raise ImportFailed(_read_error(str(error))) from error

    city_hint = city_hint.strip()[:100]
    batch = ImportBatch.objects.create(
        user=user,
        file_name=file_name[:255],
        file_hash=file_hash,
        city_hint=city_hint,
        list_cities={
            name[:200]: guess_city(name) or city_hint
            for name in dict.fromkeys(row.list_name for row in reading.rows)
        },
        lists_ready=False,
        language=language,
        unreadable=reading.unreadable,
    )
    known = set(
        SavedPlace.objects.filter(user=user)
        .exclude(import_key="")
        .values_list("import_key", flat=True)
    )
    rows = []
    for position, row in enumerate(reading.rows):
        duplicate = row.key in known
        known.add(row.key)
        rows.append(
            ImportRow(
                batch=batch,
                position=position,
                list_name=row.list_name[:200],
                name=row.name[:200],
                note=row.note,
                google_url=row.url[:1000] if row.url.startswith(("http://", "https://")) else "",
                address=row.address[:300],
                lat=row.lat,
                lon=row.lon,
                import_key=row.key,
                state=ImportRow.State.DUPLICATE if duplicate else ImportRow.State.PENDING,
            )
        )
    ImportRow.objects.bulk_create(rows)
    return batch


CITY_IN_NAME = re.compile(
    r"(?:^|\s)(?:in|at|σε|στην|στη|στον|στο|στα)\s+(?P<city>[^\d(][^()]*?)\s*(?:\(\d+\))?$",
    re.IGNORECASE,
)


def guess_city(list_name):
    """The city a list's name mentions, such as "Activities in London" or "Φαγητό στην Αθήνα"."""
    match = CITY_IN_NAME.search(list_name.strip())
    return match.group("city").strip()[:100] if match else ""


def confirm_lists(batch, cities):
    """The person has seen the lists and their cities: matching can start."""
    known = set(batch.list_cities or {})
    batch.list_cities = {name: (cities.get(name) or "").strip()[:100] for name in known}
    batch.lists_ready = True
    batch.save(update_fields=["list_cities", "lists_ready"])
    return batch


@transaction.atomic
def rematch_list(batch, *, list_name, city):
    """Search one list's unsure and unmatched entries again, in the given city.

    Entries kept as they were in Google Maps are upgraded in place when found, so nothing the
    person did with them since (status, notes, plans) is lost. Returns how many will be searched.
    """
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    # Checked against the rows, since imports from before cities per list have none stored.
    if not batch.rows.filter(list_name=list_name).exists():
        raise ImportFailed(_("That list isn't in this import."))
    batch.list_cities = {**batch.list_cities, list_name: city.strip()[:100]}
    batch.save(update_fields=["list_cities"])
    again = (
        batch.rows.filter(list_name=list_name)
        .exclude(name="")
        .filter(
            models.Q(state=ImportRow.State.REVIEW)
            | models.Q(state=ImportRow.State.ADDED, match=ImportRow.Match.UNMATCHED)
        )
    )
    return again.update(state=ImportRow.State.PENDING, candidates=[], match="")


def list_overview(batch):
    """Each list in the import with its city and how its entries went."""
    lists = {
        name: {
            "name": name,
            "city": city,
            "total": 0,
            "pins": 0,
            "matched": 0,
            "unmatched": 0,
            "review": 0,
            "pending": 0,
        }
        for name, city in (batch.list_cities or {}).items()
    }
    for row in batch.rows.only("list_name", "lat", "state", "match"):
        entry = lists.setdefault(
            row.list_name,
            {"name": row.list_name, "city": batch.city_for(row.list_name), "total": 0,
             "pins": 0, "matched": 0, "unmatched": 0, "review": 0, "pending": 0},
        )  # fmt: skip
        entry["total"] += 1
        entry["pins"] += row.lat is not None
        entry["matched"] += row.match == ImportRow.Match.CONFIRMED
        entry["unmatched"] += row.state == ImportRow.State.ADDED and row.match == "unmatched"
        entry["review"] += row.state == ImportRow.State.REVIEW
        entry["pending"] += row.state == ImportRow.State.PENDING
    return sorted(lists.values(), key=lambda entry: -entry["total"])


def _row_fields(row):
    return {
        "name": row.name,
        "note": row.note,
        "list_name": row.list_name,
        "google_url": row.google_url,
        "lat": row.lat,
        "lon": row.lon,
        "address": row.address,
        "import_key": row.import_key,
    }


def _store(row, found):
    if row.saved_place_id is not None:
        # Searched again after being kept as in Google Maps: upgrade that entry if found.
        if found is not None:
            row.saved_place = place_services.rehome(
                row.saved_place, found, google_url=row.google_url
            )
        row.state = ImportRow.State.ADDED
        return
    saved, created = place_services.save_import(row.batch.user, found=found, **_row_fields(row))
    row.saved_place = saved
    row.state = ImportRow.State.ADDED if created else ImportRow.State.DUPLICATE


def _match(row, language):
    """Look the entry up on the map and act on what's found. Raises SearchUnavailable."""
    has_spot = row.lat is not None and row.lon is not None
    if not row.name:
        # A dropped pin has nothing to search by, so it's kept as the pin it is.
        decision = matching.Decision("unmatched")
    else:
        results = osm.search(
            row.name,
            near="" if has_spot else row.batch.city_for(row.list_name),
            language=language,
            around=(row.lat, row.lon) if has_spot else None,
        )
        decision = matching.decide(row.name, row.lat, row.lon, results)

    row.match = decision.match
    if decision.match == "uncertain":
        row.state = ImportRow.State.REVIEW
        row.candidates = [dataclasses.asdict(found) for found in decision.candidates]
    else:
        _store(row, decision.chosen)
    row.save()


def process_some(batch, *, seconds=None, limit=None):
    """Match the next few waiting entries. Returns False if the map's search is unavailable."""
    if not batch.lists_ready:
        return True
    seconds = STEP_SECONDS if seconds is None else seconds
    limit = STEP_ROWS if limit is None else limit
    started = time.monotonic()
    for _step in range(limit):
        if time.monotonic() - started > seconds:
            break
        with transaction.atomic():
            # Skips a row another open tab is already matching.
            row = (
                batch.rows.select_for_update(skip_locked=True)
                .filter(state=ImportRow.State.PENDING)
                .select_related("batch__user")
                .first()
            )
            if row is None:
                break
            try:
                _match(row, batch.language)
            except osm.SearchUnavailable:
                return False
    return True


@transaction.atomic
def resolve(row, *, choice):
    """The person's answer for an unsure entry: a candidate's number, "keep" or "skip"."""
    row = ImportRow.objects.select_for_update().select_related("batch__user").get(pk=row.pk)
    if row.state != ImportRow.State.REVIEW:
        raise ImportFailed(_("This entry was already dealt with."))
    if choice == "skip" and row.saved_place_id is None:
        row.state = ImportRow.State.SKIPPED
    elif choice == "skip":
        # Already on the list from the first search: "don't import" means leave it as it was.
        row.state = ImportRow.State.ADDED
    elif choice == "keep":
        _store(row, None)
    else:
        try:
            candidate = row.candidates[int(choice)]
            found = osm.Found(**candidate)
        except (ValueError, IndexError, TypeError) as error:
            raise ImportFailed(_("Please choose one of the places shown.")) from error
        row.match = ImportRow.Match.CONFIRMED
        _store(row, found)
    row.save()
    return row


def summary(batch):
    counts = dict.fromkeys(ImportRow.State.values, 0)
    for state in batch.rows.values_list("state", flat=True):
        counts[state] += 1
    counts["total"] = sum(counts.values())
    counts["done"] = counts["total"] - counts["pending"]
    return counts
