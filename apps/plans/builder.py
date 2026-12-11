"""Putting together suggested days for a city: the ideas, the choice and the times.

The ideas are the city's Wikivoyage listings and the person's own saved places there. An AI, when
one is set up, picks a balanced mix for each day and says why in the person's language; otherwise
simple rules pick the most notable sights, close to each other, with places to eat and drink near
them, favouring the cheap and traditional ones locals use. Either way the times are worked out
here, around what is already planned that day.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.utils import translation

from apps.core.geo import distance_metres
from apps.core.text import search_key
from apps.places.models import Category, SavedPlace
from apps.places.selectors import saved_places_for
from apps.trips import routing
from apps.trips.models import ItineraryItem
from apps.trips.selectors import in_cities, shared_places

from . import ai, wikivoyage
from .models import PlanDraft, PlanItem

# A saved place to eat is kept for a meal near the day's places, within this distance.
NEAR_KM = 3.0
SIGHTS_PER_DAY = {"relaxed": 3, "normal": 4, "packed": 6}
# How many ideas beyond the plan are kept to swap in or add, per kind.
SPARE = {"sight": 18, "eat": 14, "drink": 8}
# Sent to the AI: enough to choose well, few enough to answer quickly.
AI_CANDIDATES = {"sight": 60, "eat": 40, "drink": 20}
DAY_STARTS = time(10, 0)
GAP_MINUTES = 15
EARLIEST = {"lunch": time(13, 0), "dinner": time(19, 30), "drink": time(21, 0)}
MINUTES = {"lunch": 75, "dinner": 90, "drink": 75}
SIGHT_MINUTES = {Category.MUSEUM: 120, Category.NATURE: 75}
# Words in a listing that say ordinary people eat or drink there, not only visitors.
LOCAL_WORDS = (
    "local",
    "traditional",
    "milk bar",
    "bar mleczny",
    "home-made",
    "homemade",
    "regional",
    "typical",
    "family",
    "since 19",
    "dates back",
    "market",
    "students",
    "cheap",
    "no-frills",
    "authentic",
    "hidden",
    "neighbourhood",
    "neighborhood",
    "craft beer",
    "vodka",
    "pierogi",
)
MUSEUM_WORDS = ("museum", "gallery", "muzeum", "galeria", "exhibition")
NATURE_WORDS = ("park", "garden", "zoo", "river", "forest", "botanic", "mound", "lake")
SLOT_FOR_KIND = {"see": "sight", "do": "sight", "eat": "eat", "drink": "drink"}


class NoGuide(Exception):
    """The city has no Wikivoyage guide, or no spot in it to find one by."""


@dataclass
class Idea:
    key: str
    kind: str  # sight, eat or drink
    name: str
    category: str
    lat: float
    lon: float
    address: str = ""
    district: str = ""
    content: str = ""
    details: str = ""
    url: str = ""
    wikidata: str = ""
    tier: str = ""
    score: float = 0.0
    saved_place: SavedPlace | None = None
    why: str = ""
    extra: dict = field(default_factory=dict)


# The days


@dataclass
class Day:
    date: date
    light: bool
    busy: list  # (start, end) times already taken


def _busy_for(item, *, first_day, last_day):
    if not item.is_transport:
        return [(item.starts_at, item.ends_at)]
    # Arriving: nothing before getting out of the airport or station and settling in.
    if first_day:
        settled = (datetime.combine(item.date, item.out_at) + timedelta(minutes=45)).time()
        return [(time(0, 0), settled if item.out_at > item.starts_at else time(23, 59))]
    # Leaving: nothing after setting off for it.
    if last_day:
        return [(item.leave_at, time(23, 59))]
    return [(item.leave_at, item.out_at)]


def days_of(stop):
    """The city's days, with what's already planned on each, and which are only partly free."""
    other_days = set()
    for other in stop.trip.stops.exclude(pk=stop.pk):
        day = other.starts_on
        while day <= other.ends_on:
            other_days.add(day)
            day += timedelta(days=1)
    items = list(
        stop.trip.items.filter(date__range=(stop.starts_on, stop.ends_on)).exclude(
            status=ItineraryItem.Status.SKIPPED
        )
    )
    days = []
    day = stop.starts_on
    while day <= stop.ends_on:
        first, last = day == stop.starts_on, day == stop.ends_on
        busy = []
        moving = day in other_days
        for item in items:
            if item.date == day:
                busy.extend(_busy_for(item, first_day=first, last_day=last))
                moving = moving or item.is_transport
        days.append(Day(date=day, light=moving, busy=sorted(busy)))
        day += timedelta(days=1)
    return days


# The ideas


def _spot(stop, saved):
    if stop.has_stay:
        return stop.stay_lat, stop.stay_lon
    points = [(s.place.lat, s.place.lon) for s in saved if s.place.lat is not None]
    if points:
        return (
            sum(lat for lat, _lon in points) / len(points),
            sum(lon for _lat, lon in points) / len(points),
        )
    return None


def saved_in(user, stop):
    """The places still to visit in the city: the person's own, then those the others on the trip
    share, once per place."""
    keys = [search_key(stop.city.name_el, stop.city.name_en)]
    own = [
        saved
        for saved in saved_places_for(user).filter(status=SavedPlace.Status.WANT)
        if saved.place.lat is not None and in_cities(saved.place, keys)
    ]
    seen = {saved.place_id for saved in own}
    theirs = [
        saved
        for saved in shared_places(stop.trip, viewer=user)
        if saved.status == SavedPlace.Status.WANT
        and saved.place.lat is not None
        and saved.place_id not in seen
        and in_cities(saved.place, keys)
    ]
    return own + theirs


def _category(listing):
    text = f"{listing.name} {listing.content}".lower()
    if listing.kind in ("eat", "drink"):
        return Category.EAT
    if any(word in text for word in MUSEUM_WORDS):
        return Category.MUSEUM
    if any(word in text for word in NATURE_WORDS):
        return Category.NATURE
    return Category.SEE


def _local(text):
    text = text.lower()
    return sum(word in text for word in LOCAL_WORDS)


def _score(listing, fame=0):
    score = 0.0
    year = listing.lastedit[:4]
    if year.isdigit():
        score += 1.0 if int(year) >= 2022 else (-2.0 if int(year) <= 2018 else 0.0)
    if listing.kind in ("see", "do"):
        # Known in many languages: one of the city's highlights. Activities (kind "do") without
        # that, such as tours and trampoline parks, come last.
        score += min(fame / 6, 7.0) + (1.0 if listing.wikidata else 0.0)
        score += min(len(listing.content) / 200, 1.5)
        score -= 1.5 if listing.kind == "do" and fame < 10 else 0.0
    else:
        score += min(_local(f"{listing.name} {listing.content}"), 3) * 1.5
        score += {"budget": 1.5, "mid": 1.0}.get(listing.tier, 0.3)
        score += 0.5 if listing.hours else 0.0
    return score


def _details(listing):
    return " · ".join(part for part in (listing.price, listing.hours) if part)[:500]


def ideas_for(user, stop):
    """Every idea for the city, best first within each kind. The saved places come first; without
    a guide they're the only ideas. Raises NoGuide when there's nothing at all."""
    saved = saved_in(user, stop)
    spot = _spot(stop, saved)
    if spot is None:
        raise NoGuide
    try:
        title = wikivoyage.city_title(*spot)
        for name in (stop.city.name_en, stop.city.name_el):
            title = title or wikivoyage.title_by_name(name)
        listings = wikivoyage.listings(title) if title else []
    except wikivoyage.Unavailable as error:
        if not saved:
            raise NoGuide from error
        title, listings = "", []
    if not listings and not saved:
        raise NoGuide
    sights = [listing for listing in listings if listing.kind in ("see", "do")]
    found_ids = wikivoyage.wikidata_by_name(sights) if sights else {}
    qid_of = {
        listing.key: listing.wikidata or found_ids.get(listing.key, "") for listing in listings
    }
    qids = [qid for qid in qid_of.values() if qid]
    known = wikivoyage.fame(qids) if qids else {}
    ideas, taken = [], set()
    # What the trip's plan already has isn't suggested again.
    for item in stop.trip.items.exclude(place=None).select_related("place"):
        for name in (item.place.name, item.place.name_el, item.place.name_en):
            if name:
                taken.add(search_key(name))
        if item.place.wikidata:
            taken.add(item.place.wikidata)
    for entry in saved:
        place = entry.place
        kind = "eat" if entry.category == Category.EAT else "sight"
        ideas.append(
            Idea(
                key=f"saved:{entry.pk}",
                kind=kind,
                name=place.display_name,
                category=entry.category,
                lat=place.lat,
                lon=place.lon,
                address=place.address,
                wikidata=place.wikidata,
                score=8.0 + (3.0 if entry.must_see else 0.0),
                saved_place=entry,
            )
        )
        taken.add(search_key(place.name, place.name_el, place.name_en))
        if place.wikidata:
            taken.add(place.wikidata)
    for listing in listings:
        if search_key(listing.name) in taken or (listing.wikidata and listing.wikidata in taken):
            continue
        taken.add(search_key(listing.name))
        ideas.append(
            Idea(
                key=listing.key,
                kind=SLOT_FOR_KIND[listing.kind],
                name=listing.name,
                category=_category(listing),
                lat=listing.lat,
                lon=listing.lon,
                address=listing.address,
                district=listing.district,
                content=listing.content,
                details=_details(listing),
                url=listing.url,
                wikidata=qid_of[listing.key],
                tier=listing.tier,
                score=_score(listing, known.get(qid_of[listing.key], 0)),
            )
        )
    ideas.sort(key=lambda idea: -idea.score)
    return title, ideas


# Choosing by rules


def _km(a, b):
    return distance_metres(a.lat, a.lon, b.lat, b.lon) / 1000


def _first_sentence(text):
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return sentence[:200]


TYPE_WORDS = (
    "synagogue",
    "church",
    "basilica",
    "cathedral",
    "chapel",
    "monastery",
    "museum",
    "gallery",
    "park",
    "garden",
    "palace",
    "castle",
    "square",
    "street",
    "cemetery",
    "bridge",
    "tower",
    "theatre",
    "theater",
    "market",
    "monument",
    "memorial",
    "gate",
)


def type_of(idea):
    """A rough type from the name, so one day isn't five synagogues or five churches."""
    name = idea.name.lower()
    return next((word for word in TYPE_WORDS if word in name), idea.category)


def _nearest(pool, near, *, used, weight=2.5, seen=()):
    best = None
    for idea in pool:
        if idea.key in used:
            continue
        value = idea.score - weight * _km(idea, near)
        value -= 4.0 * list(seen).count(type_of(idea))
        if best is None or value > best[0]:
            best = (value, idea)
    return best[1] if best else None


# The part of the day sights are planned in, and the time one takes with getting there.
DAY_ENDS = time(20, 0)
MINUTES_PER_SIGHT = 100


def _minutes(value):
    return value.hour * 60 + value.minute


def free_minutes(day):
    """Free time between the day's start and evening, counting only stretches long enough for a
    visit, so a day already full gets nothing squeezed in after dark."""
    start, end = _minutes(DAY_STARTS), _minutes(DAY_ENDS)
    free, cursor = 0, start
    for taken_start, taken_end in sorted(day.busy):
        gap = min(_minutes(taken_start), end) - cursor
        if gap >= MINUTES_PER_SIGHT:
            free += gap
        cursor = max(cursor, _minutes(taken_end) + GAP_MINUTES)
    if end - cursor >= MINUTES_PER_SIGHT:
        free += end - cursor
    return free


def sights_for(day, pace):
    """How many sights the day has room for, at this pace and with what's already planned."""
    wanted = max(1, SIGHTS_PER_DAY[pace] // 2) if day.light else SIGHTS_PER_DAY[pace]
    return min(wanted, free_minutes(day) // MINUTES_PER_SIGHT)


# When each meal is usually had: a day whose plan already has something then has it covered.
MEAL_TIMES = {"lunch": (time(12, 30), time(14, 30)), "dinner": (time(19, 0), time(21, 30))}


def meals_for(day):
    """The meals and drinks to suggest: none at a time the day's plan already covers, such as a
    lunch already booked, and no lunch on a day spent partly travelling."""
    wanted = []
    for slot in ("lunch", "dinner"):
        if slot == "lunch" and day.light:
            continue
        start, end = MEAL_TIMES[slot]
        if any(taken_start < end and start < taken_end for taken_start, taken_end in day.busy):
            continue
        wanted.append(slot)
    if "dinner" in wanted:
        wanted.append("drink")
    return wanted


def _mine(pool):
    return [idea for idea in pool if idea.saved_place is not None]


def choose_by_rules(days, ideas, pace):
    """{date: [(idea, slot, why)]}: the saved places first, a few close together on each day, then
    notable sights near them for the time left, with food and drink nearby, the saved ones first.
    """
    sights = [idea for idea in ideas if idea.kind == "sight"]
    eats = [idea for idea in ideas if idea.kind == "eat"]
    drinks = [idea for idea in ideas if idea.kind == "drink"]
    count_for = {day.date: sights_for(day, pace) for day in days}
    used, chosen_on = set(), {day.date: [] for day in days}
    # The saved sights, the must-sees first, grouped by how close they are.
    for day in days:
        chosen = chosen_on[day.date]
        anchor = next((idea for idea in _mine(sights) if idea.key not in used), None)
        while anchor is not None and len(chosen) < count_for[day.date]:
            chosen.append(anchor)
            used.add(anchor.key)
            anchor = _nearest(_mine(sights), anchor, used=used)
    # Free time left: the guide's sights, near what the day already has.
    for day in days:
        chosen = chosen_on[day.date]
        if chosen:
            anchor = _nearest(sights, chosen[-1], used=used, seen=[type_of(i) for i in chosen])
        else:
            anchor = next((idea for idea in sights if idea.key not in used), None)
        while anchor is not None and len(chosen) < count_for[day.date]:
            chosen.append(anchor)
            used.add(anchor.key)
            anchor = _nearest(sights, anchor, used=used, seen=[type_of(i) for i in chosen])
    plan = {}
    for day in days:
        chosen = chosen_on[day.date]
        day_plan = [(idea, "sight", idea.why or _first_sentence(idea.content)) for idea in chosen]
        # A day with no sights still gets a saved place to eat at, if there's one left.
        around = chosen or [idea for idea in _mine(eats) if idea.key not in used][:1]
        if around:
            middle = around[len(around) // 2 - 1 if len(around) > 1 else 0]
            wanted = meals_for(day)
            meals = [("lunch", middle, eats)] if "lunch" in wanted else []
            meals += [("dinner", around[-1], eats)] if "dinner" in wanted else []
            meals += [("drink", around[-1], drinks)] if "drink" in wanted else []
            for slot, near, pool in meals:
                mine = [idea for idea in _mine(pool) if _km(idea, near) <= NEAR_KM]
                others = [idea for idea in pool if idea.saved_place is None]
                found = _nearest(mine, near, used=used) or _nearest(others, near, used=used)
                if found is not None:
                    used.add(found.key)
                    day_plan.append((found, slot, found.why or _first_sentence(found.content)))
        plan[day.date] = day_plan
    _fit_saved_meals(days, plan, eats, used)
    return plan, []


def _fit_saved_meals(days, plan, eats, used):
    """Saved places to eat still left go on the day whose places are closest: in a free meal, or
    instead of a meal the guide suggested."""
    for idea in _mine(eats):
        if idea.key in used:
            continue
        best = None
        for day in days:
            picks = plan[day.date]
            meals = [slot for slot in meals_for(day) if slot != "drink"]
            taken = {slot: index for index, (_i, slot, _w) in enumerate(picks)}
            free = [slot for slot in meals if slot not in taken]
            theirs = [
                slot
                for slot in meals
                if slot in taken and picks[taken[slot]][0].saved_place is None
            ]
            if not free and not theirs:
                continue
            distance = min((_km(idea, pick) for pick, _s, _w in picks), default=0)
            if best is None or distance < best[0]:
                best = (distance, day.date, free[0] if free else theirs[0])
        if best is None:
            continue
        _distance, day, slot = best
        picks = plan[day]
        picks[:] = [pick for pick in picks if pick[1] != slot]
        picks.append((idea, slot, idea.why or _first_sentence(idea.content)))
        used.add(idea.key)


# Choosing with the AI

SYSTEM = (
    "You plan city days for a traveller who likes what locals do: neighbourhood places, local "
    "food and drink, markets and everyday spots, as well as the city's real highlights. You only "
    "ever choose from the numbered ideas you are given, and you answer with JSON only."
)


def _shortlist(ideas):
    counts = dict.fromkeys(AI_CANDIDATES, 0)
    picked = []
    for idea in ideas:
        if counts[idea.kind] < AI_CANDIDATES[idea.kind]:
            counts[idea.kind] += 1
            picked.append(idea)
    return picked


def _prompt(stop, days, ideas, pace, language):
    city = stop.city.name_en or stop.city.name_el
    listed = [
        {
            "id": index,
            "name": idea.name,
            "kind": idea.kind,
            "category": idea.category,
            "area": idea.district,
            "price_level": idea.tier,
            "about": idea.content[:220],
            "price_and_hours": idea.details[:120],
            "on_their_list": idea.saved_place is not None,
            "lat": round(idea.lat, 4),
            "lon": round(idea.lon, 4),
        }
        for index, idea in enumerate(ideas)
    ]
    wanted = [
        {
            "date": day.date.isoformat(),
            "weekday": day.date.strftime("%A"),
            "sights": sights_for(day, pace),
            "meals": meals_for(day),
            "already_busy": [f"{start:%H:%M}-{end:%H:%M}" for start, end in day.busy],
        }
        for day in days
    ]
    language_name = "Greek" if language == "el" else "English"
    return (
        f"City: {city}. Pace: {pace}.\n"
        f"Days to plan:\n{json.dumps(wanted, ensure_ascii=False)}\n\n"
        f"Ideas:\n{json.dumps(listed, ensure_ascii=False)}\n\n"
        "Plan each day with the number of sights asked for (kind sight) and one idea for each meal "
        "asked for: lunch and dinner from kind eat, drink from kind drink or eat. Keep each day's "
        "places close together, ideally one or two areas. Mix famous highlights with places locals "
        "use: traditional and cheap eateries, milk bars, markets, neighbourhood bars. Put ideas "
        "that are on their list first: include every one of them if the days have room, before any "
        "other idea. Think about opening days, and public "
        "holidays on these dates, when places may be closed. Never use an idea twice.\n"
        f"For every choice write a short reason, at most 20 words, in {language_name}, saying "
        "what makes it worth it (what to try, what to see, why locals like it).\n"
        f"Also give up to 3 short practical tips for these days in {language_name}.\n"
        'Answer as: {"days": [{"date": "YYYY-MM-DD", "items": [{"id": 0, "slot": '
        '"sight|lunch|dinner|drink", "why": "..."}]}], "tips": ["..."]}'
    )


ALLOWED_KINDS = {
    "sight": ("sight",),
    "lunch": ("eat",),
    "dinner": ("eat",),
    "drink": ("drink", "eat"),
}


def choose_with_ai(stop, days, ideas, pace, language):
    """The AI's choice in the same form as the rules'. Raises ai.Unavailable."""
    shortlist = _shortlist(ideas)
    answer = ai.ask_json(SYSTEM, _prompt(stop, days, shortlist, pace, language))
    wanted = {day.date.isoformat(): day.date for day in days}
    used, plan = set(), {day.date: [] for day in days}
    for entry in answer.get("days") or []:
        day = wanted.get(str(entry.get("date", "")))
        if day is None:
            continue
        for item in entry.get("items") or []:
            index, slot = item.get("id"), item.get("slot")
            if not isinstance(index, int) or not 0 <= index < len(shortlist) or index in used:
                continue
            if slot not in PlanItem.Slot.values:
                continue
            idea = shortlist[index]
            if idea.kind not in ALLOWED_KINDS[slot]:
                continue
            used.add(index)
            plan[day].append((idea, slot, str(item.get("why", ""))[:300]))
    if not any(plan.values()):
        raise ai.Unavailable("the answer had no usable choices")
    tips = [str(tip)[:300] for tip in (answer.get("tips") or []) if str(tip).strip()][:3]
    return plan, tips


# Times


def _plus(value, minutes):
    moment = datetime.combine(date(2000, 1, 1), value) + timedelta(minutes=minutes)
    if moment.date() != date(2000, 1, 1):
        return time(23, 59)
    return moment.time()


def _minutes_for(item):
    if item.slot == PlanItem.Slot.SIGHT:
        return SIGHT_MINUTES.get(item.category, 60)
    return MINUTES[item.slot]


def _clear_of(start, minutes, busy):
    """The first start at or after `start` whose visit overlaps nothing already taken."""
    moved = True
    while moved:
        moved = False
        end = _plus(start, minutes)
        for taken_start, taken_end in busy:
            if start < taken_end and taken_start < end:
                start = _plus(taken_end, GAP_MINUTES)
                moved = True
    return start


def ordered(items):
    """Sights in their order, lunch halfway through them, then dinner and drinks."""
    sights = [item for item in items if item.slot == PlanItem.Slot.SIGHT]
    by_slot = {item.slot: item for item in items if item.slot != PlanItem.Slot.SIGHT}
    extras = [
        item
        for item in items
        if item.slot != PlanItem.Slot.SIGHT and by_slot.get(item.slot) is not item
    ]
    half = (len(sights) + 1) // 2
    order = sights[:half]
    order += [by_slot[slot] for slot in ("lunch",) if slot in by_slot]
    order += sights[half:]
    order += [by_slot[slot] for slot in ("dinner", "drink") if slot in by_slot]
    return order + extras


# Further than this on foot, the plan assumes public transport.
LONGEST_WALK_MINUTES = 30


def travel_minutes(a, b):
    """Time to get from one suggestion to the next, rounded up to five minutes: walking when it's
    near, public transport when it isn't, never less than the usual gap."""
    leg = routing.estimate(routing.Mode.WALK, a, b)
    if leg.minutes > LONGEST_WALK_MINUTES:
        leg = routing.estimate(routing.Mode.TRANSIT, a, b)
    return max(GAP_MINUTES, -(-leg.minutes // 5) * 5)


def retime(draft, day):
    """Give the day's suggestions times, in order, around what's planned and any times chosen."""
    items = sorted(draft.items.filter(date=day), key=lambda item: (item.position, item.pk))
    existing = next((d for d in days_of(draft.stop) if d.date == day), None)
    busy = list(existing.busy if existing else [])
    busy += [(item.starts_at, item.ends_at) for item in items if item.time_fixed]
    cursor, previous = DAY_STARTS, None
    for position, item in enumerate(ordered(items)):
        item.position = position
        if not item.time_fixed:
            minutes = _minutes_for(item)
            ready = _plus(cursor, travel_minutes(previous, item)) if previous else cursor
            start = max(ready, EARLIEST.get(item.slot, ready))
            start = _clear_of(start, minutes, busy)
            item.starts_at, item.ends_at = start, _plus(start, minutes)
        cursor, previous = item.ends_at, item
        item.save(update_fields=["position", "starts_at", "ends_at"])


# Putting it together


def _item(draft, idea, *, slot, why, day=None, position=0):
    return PlanItem(
        draft=draft,
        date=day,
        position=position,
        slot=slot,
        name=idea.name,
        category=idea.category,
        lat=idea.lat,
        lon=idea.lon,
        address=idea.address,
        district=idea.district,
        why=why,
        details=idea.details,
        url=idea.url,
        wikidata=idea.wikidata,
        score=idea.score,
        saved_place=idea.saved_place,
    )


def _spare_slot(idea):
    return (
        PlanItem.Slot.SIGHT
        if idea.kind == "sight"
        else (PlanItem.Slot.DRINK if idea.kind == "drink" else PlanItem.Slot.DINNER)
    )


@transaction.atomic
def build(user, stop, *, pace):
    """A new draft for the city. Raises NoGuide when there's nothing to suggest from."""
    title, ideas = ideas_for(user, stop)
    days = days_of(stop)
    language = translation.get_language() or "en"
    by_ai, tips = False, []
    if ai.enabled():
        try:
            plan, tips = choose_with_ai(stop, days, ideas, pace, language)
            by_ai = True
        except ai.Unavailable:
            plan = None
    if not by_ai:
        plan, tips = choose_by_rules(days, ideas, pace)
    draft = PlanDraft.objects.create(
        trip=stop.trip,
        stop=stop,
        created_by=user,
        pace=pace,
        by_ai=by_ai,
        source_title=title,
        tips=tips,
    )
    chosen = set()
    rows = []
    for day, picks in plan.items():
        for position, (idea, slot, why) in enumerate(picks):
            chosen.add(idea.key)
            rows.append(_item(draft, idea, slot=slot, why=why, day=day, position=position))
    spare = dict.fromkeys(SPARE, 0)
    for idea in ideas:
        if idea.key in chosen:
            continue
        # Saved places that didn't fit are always kept, to show clearly and swap in.
        if idea.saved_place is None:
            if spare[idea.kind] >= SPARE[idea.kind]:
                continue
            spare[idea.kind] += 1
        why = _first_sentence(idea.content)
        rows.append(_item(draft, idea, slot=_spare_slot(idea), why=why))
    PlanItem.objects.bulk_create(rows)
    for day in plan:
        retime(draft, day)
    return draft
