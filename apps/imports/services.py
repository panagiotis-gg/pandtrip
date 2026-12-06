"""Importing Google Maps saved places: read the upload, match it bit by bit, then review.

Matching asks OpenStreetMap once per entry, and its policy allows one request a second, so a big
list takes minutes. There's no background worker on the free hosting, so the import page asks for
the next few entries again and again while it's open, and picks up where it left off if closed.
"""

import dataclasses
import hashlib
import time

from django.db import transaction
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
    earlier = ImportBatch.objects.filter(user=user, file_hash=file_hash).first()
    if earlier is not None:
        raise AlreadyImported(earlier)
    try:
        reading = takeout.read_upload(file_name, data)
    except takeout.TakeoutError as error:
        raise ImportFailed(_read_error(str(error))) from error

    batch = ImportBatch.objects.create(
        user=user,
        file_name=file_name[:255],
        file_hash=file_hash,
        city_hint=city_hint.strip()[:100],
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
            near="" if has_spot else row.batch.city_hint,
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
    if choice == "skip":
        row.state = ImportRow.State.SKIPPED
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
