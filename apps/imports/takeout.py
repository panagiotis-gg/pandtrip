"""Reads Google Takeout exports of saved places.

Google offers no way for an app to read saved lists, so people download them from
takeout.google.com and upload the file here. Two parts of Takeout hold them:

- "Saved": one CSV file per list, with columns such as Title, Note, URL, Tags and Comment.
  Rows rarely carry coordinates, except dropped pins, whose URL holds them.
- "Maps (your places)": "Saved Places.json", GeoJSON of starred places, with coordinates and
  usually an address.

Google has changed both formats before, so everything here is read loosely: column names in any
case, several known spellings of each field, and rows that can't be read are counted, not fatal.
This module knows nothing about the database; it only turns files into rows.
"""

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlparse

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ENTRY_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000

# Places with coordinates of exactly 0,0 are Google's way of saying "unknown".
NULL_ISLAND = (0.0, 0.0)


class TakeoutError(Exception):
    pass


@dataclass(frozen=True)
class Row:
    list_name: str
    name: str
    note: str
    url: str
    address: str = ""
    lat: float | None = None
    lon: float | None = None

    @property
    def key(self):
        """Stays the same when the same place is exported again, so re-imports skip it."""
        identity = normalize_url(self.url) or f"{self.name.lower()}|{self.lat}|{self.lon}"
        return hashlib.sha256(identity.encode()).hexdigest()[:40]


@dataclass(frozen=True)
class Reading:
    rows: list
    unreadable: int


COORDINATE_PATTERNS = (
    re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)"),
    re.compile(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"),
    re.compile(r"/search/(-?\d+(?:\.\d+)?),\s*\+?(-?\d+(?:\.\d+)?)"),
)


def _valid(lat, lon):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == NULL_ISLAND:
        return None
    return lat, lon


def coordinates_from_url(url):
    """Coordinates written into a Google Maps link, when it has them."""
    if not url:
        return None
    text = unquote(url)
    for pattern in COORDINATE_PATTERNS:
        if match := pattern.search(text):
            return _valid(float(match.group(1)), float(match.group(2)))
    query = parse_qs(urlparse(text).query)
    for value in query.get("q", []) + query.get("query", []):
        if match := re.fullmatch(r"\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\s*", value):
            return _valid(float(match.group(1)), float(match.group(2)))
    return None


def normalize_url(url):
    """The part of a Google Maps link that names the place, without tracking and view details."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    query = parse_qs(parsed.query)
    for key in ("cid", "ftid", "q", "query_place_id"):
        if query.get(key):
            return f"{parsed.netloc}{parsed.path}?{key}={query[key][0]}".lower()
    path = re.sub(r"/@[^/]*", "", parsed.path)
    return f"{parsed.netloc}{path}".lower().rstrip("/")


def _pick(record, *names):
    lowered = {str(key).strip().lower(): value for key, value in record.items()}
    for name in names:
        value = lowered.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def read_list_csv(text, list_name):
    rows, unreadable = [], 0
    for record in csv.DictReader(io.StringIO(text)):
        if not any((value or "").strip() for value in record.values() if isinstance(value, str)):
            continue
        url = _pick(record, "url")
        name = _pick(record, "title", "name")
        note = " ".join(filter(None, (_pick(record, "note"), _pick(record, "comment"))))
        coordinates = coordinates_from_url(url)
        if not name and not coordinates:
            unreadable += 1
            continue
        rows.append(
            Row(
                list_name=list_name,
                name=name,
                note=note,
                url=url,
                lat=coordinates[0] if coordinates else None,
                lon=coordinates[1] if coordinates else None,
            )
        )
    return rows, unreadable


def _feature_coordinates(feature, properties, location):
    geo = location.get("Geo Coordinates") or {}
    try:
        if geo:
            return _valid(float(geo["Latitude"]), float(geo["Longitude"]))
        lon, lat = (feature.get("geometry") or {}).get("coordinates")[:2]
        return _valid(float(lat), float(lon))
    except KeyError, TypeError, ValueError:
        return coordinates_from_url(_pick(properties, "google_maps_url", "google maps url"))


def read_saved_places_json(text, list_name):
    try:
        data = json.loads(text)
    except ValueError as error:
        raise TakeoutError("not-json") from error
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list):
        raise TakeoutError("not-geojson")
    rows, unreadable = [], 0
    for feature in features:
        if not isinstance(feature, dict):
            unreadable += 1
            continue
        properties = feature.get("properties") or {}
        location = properties.get("location") or properties.get("Location") or {}
        name = _pick(location, "name", "business name") or _pick(properties, "title", "name")
        coordinates = _feature_coordinates(feature, properties, location)
        if not name and not coordinates:
            unreadable += 1
            continue
        rows.append(
            Row(
                list_name=list_name,
                name=name,
                note=_pick(properties, "comment", "note"),
                url=_pick(properties, "google_maps_url", "google maps url"),
                address=_pick(location, "address"),
                lat=coordinates[0] if coordinates else None,
                lon=coordinates[1] if coordinates else None,
            )
        )
    return rows, unreadable


def _decode(data):
    # Takeout writes UTF-8, sometimes with a byte-order mark.
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise TakeoutError("not-text") from error


def _read_one(name, data):
    stem = PurePosixPath(name).stem
    if name.lower().endswith(".csv"):
        return read_list_csv(_decode(data), stem)
    if name.lower().endswith((".json", ".geojson")):
        return read_saved_places_json(_decode(data), stem)
    raise TakeoutError("unknown-type")


def _wanted(entry_name):
    """Only the files that hold saved places, wherever Takeout put them in the archive."""
    path = PurePosixPath(entry_name)
    lowered = [part.lower() for part in path.parts]
    if path.suffix.lower() == ".csv" and "saved" in lowered[:-1]:
        return True
    return path.name.lower() in ("saved places.json", "saved places.geojson")


def _read_zip(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise TakeoutError("bad-zip") from error
    entries = [info for info in archive.infolist() if _wanted(info.filename)]
    if not entries:
        raise TakeoutError("nothing-saved")
    # The sizes in the archive's directory are checked before anything is unpacked, and the
    # read is capped too, so a booby-trapped archive can't fill the server's memory.
    total = sum(info.file_size for info in entries)
    if total > MAX_UPLOAD_BYTES or any(info.file_size > MAX_ENTRY_BYTES for info in entries):
        raise TakeoutError("too-big")
    for info in sorted(entries, key=lambda item: item.filename):
        with archive.open(info) as handle:
            content = handle.read(MAX_ENTRY_BYTES + 1)
        if len(content) > MAX_ENTRY_BYTES:
            raise TakeoutError("too-big")
        yield info.filename, content


def read_upload(name, data):
    """Every saved place in an uploaded Takeout zip, list CSV or Saved Places JSON."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise TakeoutError("too-big")
    files = _read_zip(data) if name.lower().endswith(".zip") else [(name, data)]
    rows, unreadable = [], 0
    for file_name, content in files:
        found, skipped = _read_one(file_name, content)
        rows.extend(found)
        unreadable += skipped
        if len(rows) > MAX_ROWS:
            raise TakeoutError("too-many")
    if not rows and not unreadable:
        raise TakeoutError("empty")
    return Reading(rows=rows, unreadable=unreadable)
