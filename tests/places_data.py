"""Search results shaped like Nominatim's jsonv2 answers, so tests never call the real service."""

from apps.places import osm

PASTEIS = {
    "osm_type": "node",
    "osm_id": 1234567,
    "lat": "38.6975",
    "lon": "-9.2032",
    "category": "shop",
    "type": "pastry",
    "name": "Pastéis de Belém",
    "display_name": "Pastéis de Belém, Rua de Belém, Lisboa, Portugal",
    "address": {
        "road": "Rua de Belém",
        "house_number": "84",
        "postcode": "1300-085",
        "city": "Lisboa",
        "country": "Portugal",
    },
    "extratags": {"opening_hours": "Mo-Su 08:00-23:00", "website": "https://pasteisdebelem.pt"},
    "namedetails": {"name": "Pastéis de Belém", "name:el": "Πατίσερι του Μπελέμ"},
}

MUSEUM = {
    "osm_type": "way",
    "osm_id": 7654321,
    "lat": "38.6916",
    "lon": "-9.2160",
    "category": "tourism",
    "type": "museum",
    "name": "Museu de Marinha",
    "address": {"city": "Lisboa", "country": "Portugal"},
    "extratags": {"website": "javascript:alert(1)"},
    "namedetails": {"name": "Museu de Marinha", "name:en": "Navy Museum"},
}


def found(item=PASTEIS):
    return osm.parse(item)
