import json
from urllib.parse import urlparse

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.formats import get_format
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.places.models import Category
from apps.trips import weather

from . import snapshot, sync
from .models import PushSubscription


def _signed_in(request):
    """The JSON endpoints answer 401 instead of redirecting, so the phone knows to stop."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "signed-out"}, status=401)
    return None


@never_cache
@require_GET
def snapshot_view(request):
    if refusal := _signed_in(request):
        return refusal
    return JsonResponse(snapshot.build(request.user))


@never_cache
@require_POST
def sync_view(request):
    if refusal := _signed_in(request):
        return refusal
    try:
        ops = json.loads(request.body or b"{}").get("ops", [])
    except ValueError, AttributeError:
        return JsonResponse({"error": "unreadable"}, status=400)
    if not isinstance(ops, list):
        return JsonResponse({"error": "unreadable"}, status=400)
    return JsonResponse({"results": sync.apply_all(request.user, ops)})


def screen_text():
    """Every piece of text the travel-day script shows, in the current language. The page is kept
    on the phone for offline use, so nothing here is about the person."""
    return {
        "profile_url": reverse("accounts:profile"),
        # Filled in by the script with the trip and the day; "0" and the date stand in for them.
        "day_url": reverse("trips:day", args=[0, "DAY"]),
        "new_trip_url": reverse("trips:new"),
        "new_trip": _("New trip"),
        "add_to_day": _("Add to this day"),
        "profile": _("Profile"),
        "days": _("Days"),
        "today": _("Today"),
        "open_trip": _("Open the trip"),
        "switch_trip": _("Change trip"),
        "day_of": _("day %(day)s of %(days)s"),
        "your_day": _("Your day"),
        "next": _("Next"),
        "leave_in": _("Leave in %(time)s"),
        "leave_now": _("Leave now"),
        "under_way": _("Now"),
        "hours_short": _("h"),
        "swipe_done": _("Swipe right when done"),
        "done": _("Done"),
        "undo": _("Undo"),
        "leave": _("Leave"),
        "at_airport": _("At the airport"),
        "at_port": _("At the port"),
        "at_station": _("At the station"),
        "before": _("%(minutes)s min before"),
        "departs": _("Departs"),
        "arrives": _("Arrives"),
        "arrives_next_day": _("next day"),
        "out_around": _("out around %(time)s"),
        "language": get_language(),
        "decimal_separator": get_format("DECIMAL_SEPARATOR"),
        "offline": _("You're offline. You're seeing what's saved on this phone."),
        "offline_since": _("You're offline. You're seeing what was saved at %(time)s."),
        "waiting_one": _("%(count)s change is waiting to be sent."),
        "waiting_many": _("%(count)s changes are waiting to be sent."),
        "conflicts_title": _("Changed somewhere else"),
        "conflict_text": _(
            "Someone changed this while you were offline. Which version should stay?"
        ),
        "keep_mine": _("Keep mine"),
        "keep_theirs": _("Keep theirs"),
        "dismiss": _("OK"),
        "change_done": _("You ticked it off."),
        "change_undone": _("You unticked it."),
        "change_note": _("You edited its note."),
        "change_time": _("You changed its time."),
        "change_status": _("You changed its status."),
        "change_pin": _("You saved a pin."),
        "change_pin_removed": _("You removed a pin."),
        "minutes": _("min"),
        "route": _("Directions in Google Maps"),
        "ride": _("Get a ride (Uber)"),
        "directions": _("Directions"),
        "directions_here": _("Directions from where you are"),
        "note": _("note"),
        "add_note": _("Add a note"),
        "edit_note": _("Edit the note"),
        "save": _("Save"),
        "mark_done": _("Mark %(name)s as done"),
        "undo_done": _("%(name)s: done. Tap to undo."),
        "previous_day": _("Previous day"),
        "next_day": _("Next day"),
        "nothing_planned": _("Nothing planned for this day yet."),
        "no_trip": _("No current or upcoming trip. Plan one in Trips."),
        "loading": _("Getting your trips…"),
        "never_synced": _(
            "Nothing is saved on this phone yet. Open the app once with a connection."
        ),
        "pins_title": _("Pins"),
        "pin_hotel": _("Hotel"),
        "pin_car": _("Parking"),
        "pin_other": _("Pin"),
        "save_spot": _("Save this spot"),
        "save_spot_as": _("What is here?"),
        "pinned_at": _("Saved at %(time)s"),
        "walk_back": _("Walk back with Google Maps"),
        "how_far": _("How far is each pin from me?"),
        "remove": _("Remove"),
        "remove_pin": _("Remove the pin %(name)s"),
        "no_location": _("This phone can't share its location."),
        "location_denied": _(
            "Location is blocked for this app. On iPhone: Settings → Privacy & Security → "
            "Location Services → Safari Websites → While Using the App."
        ),
        "location_unavailable": _(
            "The phone couldn't tell where it is. Check that Location Services is on, or try "
            "near a window."
        ),
        "location_timeout": _(
            "Finding your location took too long. Try again, ideally outdoors or near a window."
        ),
        "location_needs_https": _("Location only works when the app is opened over https."),
        "places_here": _("Still to visit here (%(count)s)"),
        "scheduled": _("Scheduled"),
        "visited": _("Visited"),
        "mark_visited": _("Mark %(name)s as visited"),
        "been_there": _("Been there"),
        "not_yet": _("Not yet"),
        "mark_not_visited": _("Mark %(name)s as not visited yet"),
        "near_title": _("Near me"),
        "near_button": _("What's saved near me?"),
        "near_again": _("Check again"),
        "near_none": _("None of your places to visit is within 1.5 km."),
        "skip": _("Skip"),
        "skipped": _("Skipped this time"),
        "put_back": _("Put back"),
        "later_label": _("%(name)s and later stops: %(minutes)s minutes later"),
        "later_15": _("15 minutes later"),
        "later_30": _("30 minutes later"),
        "more": _("More"),
        "undo_done_short": _("Not done yet"),
        "change_skip": _("You skipped it."),
        "change_restore": _("You put it back."),
        "compass_n": _("to the north"),
        "compass_ne": _("to the north-east"),
        "compass_e": _("to the east"),
        "compass_se": _("to the south-east"),
        "compass_s": _("to the south"),
        "compass_sw": _("to the south-west"),
        "compass_w": _("to the west"),
        "compass_nw": _("to the north-west"),
        "weather_text": weather.text(),
        "journal": _("Journal"),
        "journal_placeholder": _("What do you want to remember about this day?"),
        "journal_add": _("Write something about today"),
        "packing_list": _("Packing list"),
        "packed_count": _("%(packed)s of %(count)s packed"),
        "packed_name": _("Packed: %(name)s"),
        "something_to_take": _("Something to take"),
        "add": _("Add"),
        "change_journal": _("You wrote in the day's journal."),
        "change_packing": _("You changed the packing list."),
    }


@login_required
@require_GET
def today(request):
    """The travel-day screen. The page itself holds no trip data: its script draws everything
    from the phone's own copy, so it looks the same with or without a connection, and the page
    can be kept by the service worker without keeping anyone's plans in it."""
    return render(request, "travel/today.html", {"text": screen_text()})


def map_text():
    return {
        "language": get_language(),
        "all": _("All"),
        "my_pins": _("My pins"),
        "to_visit": _("To visit"),
        "visited": _("Visited"),
        "hotel": _("Hotel"),
        "car": _("Parking"),
        "other": _("Pin"),
        "my_pin": _("Your pin"),
        "new_pin": _("New pin here"),
        "hint": _("Tap a pin for details. Touch and hold an empty spot to add a pin."),
        "count": _("%(count)s on the map"),
        "directions": _("Directions"),
        "open": _("Open"),
        "move": _("Move"),
        "moving": _("Drag the pin to the right spot, or tap the map there."),
        "done": _("Done"),
        "name": _("Name"),
        "save": _("Save"),
        "kind": _("Kind"),
        "remove": _("Remove"),
        "remove_confirm": _("Remove this pin?"),
        "cancel": _("Cancel"),
        "close": _("Close"),
        "me": _("Where I am"),
        "you_are_here": _("You are here"),
        "offline": _("The map needs a connection. Your pins and places are still listed here."),
        "no_location": _("The phone couldn't tell where it is."),
        "location_denied": _(
            "Location is blocked for this app. On iPhone: Settings → Privacy & Security → "
            "Location Services → Safari Websites → While Using the App."
        ),
        "never_synced": _("Open the app once with a connection to see your places here."),
        "go_here": _("Go to %(point)s"),
        "open_link": _("Go to the place in this link"),
        "search_map": _("Search the map for “%(text)s”"),
        "no_results": _("Nothing of yours matches."),
        "finding": _("Finding it…"),
        "tip": _("Tip: touch and hold the map to drop a pin."),
        "loading": _("Loading…"),
        "paste": _("Or paste a Google Maps link or the numbers"),
        "move_there": _("Move it there"),
        "on_osm": _("On OpenStreetMap"),
        "searching": _("Searching…"),
        "nothing_found": _("Nothing found on the map."),
        "in_your_places": _("In your places"),
        "search_failed": _("Search isn't available right now. Please try again later."),
        "save_place": _("Save"),
        "saving": _("Saving…"),
        "map_search_url": reverse("places:map_search"),
        "map_save_url": reverse("places:map_save"),
        "map_add_url": reverse("places:map_add"),
        "whats_here_url": reverse("places:whats_here"),
        # Filled in by the script: "/0/cities/0/" becomes the trip's and the city's.
        "stay_url": reverse("trips:stop_stay", args=[0, 0]),
        "decimal_separator": get_format("DECIMAL_SEPARATOR"),
        "stay": _("Your stay"),
        "set_stay": _("This is where I stay"),
        "stay_in": _("Where you stay in…"),
        "stay_saved": _("Saved as where you stay."),
        "stay_remove": _("Remove stay"),
        "stay_remove_confirm": _("Remove where you stay in this city?"),
        "stay_of": _("Stay in %(city)s"),
        "stay_none_editable": _("No trip you can change has a city on these dates."),
        "from_stay": _("From your stay"),
        "from_stay_in": _("From your stay in %(city)s"),
        "no_stay": _(
            "Add where you stay first: touch and hold it on the map, or search for it, then "
            "choose “This is where I stay”."
        ),
        "on_foot": _("on foot"),
        "by_transit": _("by public transport"),
        "by_car": _("by car"),
        "minutes_short": _("%(count)s min"),
        "hours_minutes": _("%(hours)s h %(minutes)s min"),
        "route_from_stay": _("Directions from your stay"),
        "estimate_note": _("Rough times from the distance; Google Maps has the real ones."),
        "place_to_visit": _("Place to visit"),
        "save_as_place": _("Save as a place to visit"),
        "place_name": _("Name"),
        "category": _("Category"),
        "categories": [[value, str(label)] for value, label in Category.choices],
        "link_url": reverse("places:link_position"),
    }


@login_required
@require_GET
def travel_map(request):
    """Saved places and pins on a map. Like Today, the page holds no data: its script reads the
    phone's own copy. Only the map pictures need a connection."""
    return render(request, "travel/map.html", {"text": map_text()})


# The server sends notifications to whatever address the phone's browser gives, so only the push
# services browsers actually use are accepted. Anything else could make the server send requests
# to an address of the sender's choosing.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "web.push.apple.com",
    ".push.apple.com",
    ".notify.windows.com",
)


def is_push_service(endpoint):
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(
        host == allowed or (allowed.startswith(".") and host.endswith(allowed))
        for allowed in PUSH_HOSTS
    )


@never_cache
@require_POST
def push_subscribe(request):
    """Remember where to send this phone's notifications."""
    if refusal := _signed_in(request):
        return refusal
    try:
        data = json.loads(request.body or b"{}")
        endpoint = data["endpoint"]
        keys = data["keys"]
        p256dh, auth = keys["p256dh"], keys["auth"]
    except ValueError, KeyError, TypeError:
        return JsonResponse({"error": "unreadable"}, status=400)
    if not (
        isinstance(endpoint, str)
        and is_push_service(endpoint)
        and len(endpoint) <= 1000
        and isinstance(p256dh, str)
        and isinstance(auth, str)
        and len(p256dh) <= 200
        and len(auth) <= 100
    ):
        return JsonResponse({"error": "unreadable"}, status=400)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": request.user, "p256dh": p256dh, "auth": auth}
    )
    return JsonResponse({"ok": True})


@never_cache
@require_POST
def push_unsubscribe(request):
    if refusal := _signed_in(request):
        return refusal
    try:
        endpoint = json.loads(request.body or b"{}")["endpoint"]
    except ValueError, KeyError, TypeError:
        return JsonResponse({"error": "unreadable"}, status=400)
    PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
    return JsonResponse({"ok": True})
