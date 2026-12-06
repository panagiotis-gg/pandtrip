import io
import json
import zipfile

import pytest

from apps.imports import takeout

from .takeout_data import (
    GREEK_SAVED_PLACES,
    LIST_CSV,
    greek_takeout_zip,
    saved_places_json,
    takeout_zip,
)


def test_the_byte_order_mark_google_adds_is_ignored():
    reading = takeout.read_upload("list.csv", LIST_CSV.encode())

    assert reading.rows[0].name == "Pastéis de Belém"


def test_a_list_csv_gives_one_row_per_saved_place():
    rows, unreadable = takeout.read_list_csv(LIST_CSV.lstrip("﻿"), "Lisbon food")

    assert [row.name for row in rows] == ["Pastéis de Belém", "Time Out Market", ""]
    assert rows[0].note == "Custard tarts"
    assert rows[1].note == "Upstairs"
    assert all(row.list_name == "Lisbon food" for row in rows)
    # The empty line is ignored; the row with only a note can't become a place.
    assert unreadable == 1


def test_a_dropped_pin_keeps_the_coordinates_from_its_link():
    rows, _unreadable = takeout.read_list_csv(LIST_CSV.lstrip("﻿"), "Pins")

    assert (rows[2].lat, rows[2].lon) == (38.7139, -9.1334)
    assert rows[0].lat is None


def test_saved_places_json_reads_both_known_layouts():
    rows, unreadable = takeout.read_saved_places_json(saved_places_json().decode(), "Saved Places")

    marinha, no_pin, acropolis = rows
    assert (marinha.name, marinha.address, marinha.note) == (
        "Museu de Marinha",
        "Praça do Império, Lisboa",
        "Boats!",
    )
    assert (marinha.lat, marinha.lon) == (38.6916, -9.2160)
    assert (no_pin.lat, no_pin.lon) == (None, None)
    assert acropolis.name == "Ακρόπολη Αθηνών"
    assert acropolis.url == "http://maps.google.com/?cid=777"
    assert (acropolis.lat, acropolis.lon) == (37.9715, 23.7257)
    assert unreadable == 1


def test_a_takeout_zip_is_read_from_the_saved_parts_only():
    reading = takeout.read_upload("takeout-20261206.zip", takeout_zip())

    assert {row.list_name for row in reading.rows} == {"Lisbon food", "Saved Places"}
    assert len(reading.rows) == 6


def test_a_single_list_or_json_can_be_uploaded_on_its_own():
    assert len(takeout.read_upload("Want to go.csv", LIST_CSV.encode()).rows) == 3
    assert len(takeout.read_upload("Saved Places.json", saved_places_json()).rows) == 3


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.google.com/maps/search/38.7139,-9.1334", (38.7139, -9.1334)),
        ("https://www.google.com/maps/search/38.7139,+-9.1334?entry=tts", (38.7139, -9.1334)),
        (
            "https://www.google.com/maps/place/X/@38.70,-9.20,17z/data=!3d38.6975!4d-9.2032",
            (38.6975, -9.2032),
        ),
        ("https://www.google.com/maps/place/X/@38.70,-9.20,17z", (38.70, -9.20)),
        ("https://maps.google.com/?q=37.97,23.72", (37.97, 23.72)),
        ("http://maps.google.com/?cid=123", None),
        ("https://www.google.com/maps/search/0,0", None),
        ("https://www.google.com/maps/search/95,10", None),
        ("", None),
    ],
)  # fmt: skip
def test_coordinates_are_read_from_google_links(url, expected):
    assert takeout.coordinates_from_url(url) == expected


def test_the_same_place_exported_twice_gets_the_same_key():
    first = takeout.Row("A", "Café", "", "https://www.google.com/maps/place/Cafe/@38.7,-9.1,17z")
    again = takeout.Row(
        "B", "Café", "new note", "https://www.google.com/maps/place/Cafe/@38.8,-9.2,15z"
    )
    other = takeout.Row("A", "Café", "", "https://www.google.com/maps/place/Other")

    assert first.key == again.key
    assert first.key != other.key


def test_links_by_cid_keep_the_cid():
    assert (
        takeout.normalize_url("http://maps.google.com/?cid=123&hl=el") == "maps.google.com/?cid=123"
    )


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("photo.jpg", b"...", "unknown-type"),
        ("broken.zip", b"PK not really", "bad-zip"),
        ("Saved Places.json", b"{not json", "not-json"),
        ("Saved Places.json", b'{"type": "Feature"}', "not-geojson"),
        ("list.csv", b"Title,Note,URL\n", "empty"),
        ("contacts.csv", b"Name,Email\n", "not-a-list"),
        ("list.csv", b"\xff\xfe\x00bad", "not-text"),
    ],
)
def test_files_that_are_not_takeout_say_why(name, data, code):
    with pytest.raises(takeout.TakeoutError, match=code):
        takeout.read_upload(name, data)


def test_a_zip_without_saved_places_says_so():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Takeout/Mail/All mail.mbox", b"x")

    with pytest.raises(takeout.TakeoutError, match="nothing-saved"):
        takeout.read_upload("takeout.zip", buffer.getvalue())


def test_a_zip_that_unpacks_to_something_huge_is_refused_before_unpacking():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Takeout/Saved/huge.csv", b"Title\n" + b"a" * (6 * 1024 * 1024))

    assert len(buffer.getvalue()) < 100_000
    with pytest.raises(takeout.TakeoutError, match="too-big"):
        takeout.read_upload("takeout.zip", buffer.getvalue())


def test_too_many_places_are_refused(monkeypatch):
    monkeypatch.setattr(takeout, "MAX_ROWS", 2)

    with pytest.raises(takeout.TakeoutError, match="too-many"):
        takeout.read_upload("list.csv", LIST_CSV.encode())


# Exports from accounts in other languages


def test_a_greek_export_is_read_like_an_english_one():
    reading = takeout.read_upload("takeout.zip", greek_takeout_zip())

    lists = {row.list_name for row in reading.rows}
    assert lists == {"Μέρη που θέλετε να επισκεφτείτε", "Αποθηκευμένα μέρη"}
    acropolis = next(row for row in reading.rows if row.name == "Ακρόπολη")
    assert acropolis.note == "Νωρίς το πρωί"
    # The tag-only row has nothing to import.
    assert reading.unreadable == 1


def test_columns_in_an_unknown_language_are_read_by_google_s_order():
    text = "Titel X,Notiz X,URL,Tags X,Kommentar X\nKaffee,Gut,https://maps.example/a,,Ja\n"

    rows, _unreadable = takeout.read_list_csv(text, "Liste")

    assert (rows[0].name, rows[0].note) == ("Kaffee", "Gut Ja")


def test_starred_places_google_lost_are_recovered_from_their_links():
    rows, unreadable = takeout.read_saved_places_json(
        json.dumps(GREEK_SAVED_PLACES), "Αποθηκευμένα μέρη"
    )

    museum, searched, pinned, link_only = rows
    assert museum.name == "Μουσείο Ακρόπολης"
    assert (searched.name, searched.lat) == ("Taverna Psaras, Plaka", None)
    assert (pinned.lat, pinned.lon) == (37.97, 23.72)
    assert (link_only.name, link_only.url) == ("", "http://maps.google.com/?ftid=0x3:0x4")
    # Google's "no location information" notice isn't the person's note.
    assert searched.note == "" and pinned.note == ""
    assert unreadable == 0


def test_a_csv_that_is_not_a_google_list_is_refused_on_its_own():
    with pytest.raises(takeout.TakeoutError, match="not-a-list"):
        takeout.read_upload("contacts.csv", b"Name,Email\nA,a@example.com\n")
