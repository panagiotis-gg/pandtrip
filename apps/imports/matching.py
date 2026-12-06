"""Decides whether a Google Maps entry is the same place as an OpenStreetMap result.

Confident matches are added straight away, unsure ones wait for the person to choose, and entries
with nothing similar on the map are kept as they are. Nothing is ever dropped.
"""

import math
from dataclasses import dataclass
from difflib import SequenceMatcher

from apps.core.text import search_key

# Same name, or near enough: "Café Lisboa" and "Cafe Lisboa Chiado".
SAME_NAME = 0.85
# A different spelling of what's probably the same name, worth asking about.
SIMILAR_NAME = 0.6
# Google and OpenStreetMap put a building's pin in slightly different spots.
SAME_SPOT_METRES = 150
CANDIDATES_SHOWN = 3


@dataclass(frozen=True)
class Decision:
    match: str  # "confirmed", "uncertain" or "unmatched"
    chosen: object = None
    candidates: tuple = ()


def distance_metres(lat1, lon1, lat2, lon2):
    """Great-circle distance, which is plenty accurate at city scale."""
    radius = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi, d_lambda = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def name_similarity(name, found):
    """How alike two names are, from 0 to 1, comparing every name the map has for the place."""
    wanted = search_key(name)
    if not wanted:
        return 0.0
    best = 0.0
    for other in (found.name, found.name_el, found.name_en):
        key = search_key(other)
        if not key:
            continue
        if wanted in key or key in wanted:
            best = max(best, 0.9 if min(len(wanted), len(key)) >= 4 else 0.7)
        best = max(best, SequenceMatcher(None, wanted, key).ratio())
    return best


def decide(name, lat, lon, results):
    if not results:
        return Decision("unmatched")
    has_spot = lat is not None and lon is not None
    scored = []
    for found in results:
        similarity = name_similarity(name, found)
        near = has_spot and distance_metres(lat, lon, found.lat, found.lon) <= SAME_SPOT_METRES
        scored.append((similarity, near, found))
    scored.sort(key=lambda item: (item[1], item[0]), reverse=True)

    if has_spot:
        close = [item for item in scored if item[1]]
        if len(close) >= 1 and close[0][0] >= SIMILAR_NAME:
            return Decision("confirmed", chosen=close[0][2])
    else:
        same = [item for item in scored if item[0] >= SAME_NAME]
        if len(same) == 1:
            return Decision("confirmed", chosen=same[0][2])

    likely = [found for similarity, near, found in scored if near or similarity >= SIMILAR_NAME]
    if not likely:
        return Decision("unmatched")
    return Decision("uncertain", candidates=tuple(likely[:CANDIDATES_SHOWN]))
