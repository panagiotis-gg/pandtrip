"""Small Takeout exports, shaped like Google's, for tests."""

import io
import json
import zipfile

LIST_CSV = (
    "﻿Title,Note,URL,Tags,Comment\n"
    "Pastéis de Belém,Custard tarts,"
    "https://www.google.com/maps/place/Past%C3%A9is+de+Bel%C3%A9m/data=!4m2!3m1!1s0xd1ecb:0x1a2b,,\n"
    "Time Out Market,,https://www.google.com/maps/place/Time+Out+Market/data=!4m2!3m1!1s0xd19:0x99,,"
    "Upstairs\n"
    # Google quotes links that contain commas, as dropped pins' links do.
    ',,"https://www.google.com/maps/search/38.7139,-9.1334",,\n'
    ",,,,\n"
    ",Just a note,,,\n"
)

SAVED_PLACES = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [-9.2160, 38.6916]},
            "properties": {
                "date": "2024-05-01T10:00:00Z",
                "google_maps_url": "http://maps.google.com/?cid=123456789",
                "location": {
                    "name": "Museu de Marinha",
                    "address": "Praça do Império, Lisboa",
                    "country_code": "PT",
                },
                "Comment": "Boats!",
            },
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {
                "google_maps_url": "http://maps.google.com/?cid=555",
                "location": {"name": "Somewhere without a pin"},
            },
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [23.7257, 37.9715]},
            "properties": {
                "Title": "Ακρόπολη",
                "Google Maps URL": "http://maps.google.com/?cid=777",
                "Location": {
                    "Business Name": "Ακρόπολη Αθηνών",
                    "Address": "Αθήνα 105 58",
                    "Geo Coordinates": {"Latitude": "37.9715", "Longitude": "23.7257"},
                },
            },
        },
        "not a feature",
    ],
}


def saved_places_json():
    return json.dumps(SAVED_PLACES).encode()


def takeout_zip(extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Takeout/Saved/Lisbon food.csv", LIST_CSV.encode())
        archive.writestr("Takeout/Maps (your places)/Saved Places.json", saved_places_json())
        archive.writestr("Takeout/archive_browser.html", b"<html></html>")
        archive.writestr("Takeout/Mail/All mail.mbox", b"not for us")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


# A Greek account's export: Google names folders, files and columns in the account's language.
GREEK_LIST_CSV = (
    "﻿Τίτλος,Σημείωση,URL,Ετικέτες,Σχόλιο\n"
    "Ακρόπολη,Νωρίς το πρωί,https://www.google.com/maps/place/Acropolis/data=!4m2!3m1!1s0x14:0x7,,\n"
    'Πινέζα,,"https://www.google.com/maps/search/37.9715,23.7257",,\n'
    ",,,Ετικέτα μόνο,\n"
)

GOOGLE_NOTICE_EL = "Δεν υπάρχουν διαθέσιμες πληροφορίες τοποθεσίας γι' αυτό το αποθηκευμένο μέρος"

GREEK_SAVED_PLACES = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [23.7257, 37.9715]},
            "properties": {
                "google_maps_url": "http://maps.google.com/?cid=1",
                "location": {"name": "Μουσείο Ακρόπολης", "address": "Αθήνα"},
            },
        },
        {
            # Google lost this one's details but kept what was searched for.
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {
                "google_maps_url": "http://maps.google.com/?q=Taverna+Psaras,+Plaka&ftid=0x1:0x2",
                "Comment": GOOGLE_NOTICE_EL,
            },
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {
                "google_maps_url": "http://maps.google.com/?q=37.97,23.72",
                "Comment": GOOGLE_NOTICE_EL,
            },
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {"google_maps_url": "http://maps.google.com/?ftid=0x3:0x4"},
        },
    ],
}


def greek_takeout_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "Takeout/Saved/Μέρη που θέλετε να επισκεφτείτε.csv", GREEK_LIST_CSV.encode()
        )
        archive.writestr(
            "Takeout/Χάρτες (τα μέρη σας)/Αποθηκευμένα μέρη.json",
            json.dumps(GREEK_SAVED_PLACES).encode(),
        )
        # Other products' files that happen to be CSV or JSON are skipped.
        archive.writestr("Takeout/Contacts/contacts.csv", b"Name,Email\nA,a@example.com\n")
        archive.writestr("Takeout/Profile/profile.json", b'{"displayName": "x"}')
    return buffer.getvalue()
