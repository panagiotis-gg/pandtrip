from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import get_language, ngettext
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.core import throttle
from apps.trips import selectors as trip_selectors
from apps.trips.selectors import default_city

from . import maplinks, nearby, osm, ratings, selectors, services, wiki
from .forms import (
    DetailsForm,
    OwnPlaceForm,
    PositionForm,
    SearchForm,
    StatusForm,
    VersionForm,
)
from .models import Category, SavedPlace, localized_name


@login_required
def place_list(request):
    status = request.GET.get("status", "open")
    if status not in selectors.STATUS_FILTERS:
        status = "open"
    category = request.GET.get("category", "")
    if category not in Category.values:
        category = ""
    text = request.GET.get("q", "").strip()[:200]
    cities = selectors.cities_of(request.user, status=status)
    city = request.GET.get("city", "")
    if city not in {name for name, _count in cities}:
        city = ""
    places = list(
        selectors.search_saved(request.user, status=status, category=category, text=text, city=city)
    )
    return render(
        request,
        "places/list.html",
        {
            "places": places,
            "city_groups": selectors.by_city(places, no_city=_("Without a city")),
            "status": status,
            "category": category,
            "text": text,
            "city": city,
            "cities": cities,
            "no_city": selectors.NO_CITY,
            "counts": selectors.counts_by_status(request.user),
            "categories": Category.choices,
            "ratings_on": ratings.enabled(),
        },
    )


# OpenStreetMap allows the whole server one request a second, so one person can't take it all.
SEARCHES_PER_MINUTE = 20


def _within_limit(request, kind):
    return throttle.allow(f"{kind}:{request.user.pk}", limit=SEARCHES_PER_MINUTE, window_seconds=60)


def _search(request, form):
    """Run a search, or explain why it couldn't run."""
    if not _within_limit(request, "search"):
        return [], _("Too many searches in a short time. Please wait a minute.")
    try:
        return (
            wiki.with_names(
                osm.search(
                    form.cleaned_data["q"], near=form.cleaned_data["near"], language=get_language()
                )
            ),
            None,
        )
    except osm.SearchUnavailable:
        return [], _("Search isn't available right now. You can add the place by hand instead.")


@login_required
def place_search(request):
    form = SearchForm(request.GET or None, initial={"near": default_city(request.user)})
    results, error = [], None
    if form.is_valid():
        results, error = _search(request, form)
    saved = {}
    if results:
        saved = dict(
            selectors.saved_places_for(request.user)
            .filter(place__osm_id__in=[r.osm_id for r in results])
            .values_list("place__osm_id", "pk")
        )
    return render(
        request,
        "places/search.html",
        {
            "form": form,
            "results": [(found, saved.get(found.osm_id)) for found in results],
            "searched": form.is_bound and form.is_valid(),
            "error": error,
        },
    )


@login_required
@require_POST
def place_save(request):
    """Save one result of a search. The search runs again (from the cache), so what's saved is
    what the map says, not whatever the browser sent."""
    form = SearchForm(request.POST)
    if not form.is_valid():
        return redirect("places:search")
    results, error = _search(request, form)
    found = next(
        (
            r
            for r in results
            if r.osm_type == request.POST.get("osm_type")
            and str(r.osm_id) == request.POST.get("osm_id")
        ),
        None,
    )
    if found is None:
        messages.error(
            request, error or _("That place couldn't be found again. Please search again.")
        )
        return redirect("places:search")
    saved, created = services.save_from_osm(request.user, found)
    if created:
        messages.success(request, _("Saved to your places."))
    else:
        messages.info(request, _("This place was already on your list."))
    return redirect("places:detail", pk=saved.pk)


@login_required
@require_http_methods(["GET", "POST"])
def place_add(request):
    form = OwnPlaceForm(request.POST or None, initial={"locality": default_city(request.user)})
    if request.method == "POST" and form.is_valid():
        saved = services.add_own_place(request.user, **form.cleaned_data)
        messages.success(request, _("Saved to your places."))
        return redirect("places:detail", pk=saved.pk)
    return render(request, "places/add.html", {"form": form})


def _plan_choices(user):
    """The next trip this person can plan, with its days, for "add to a day"."""
    from apps.trips import itinerary
    from apps.trips import selectors as trip_selectors

    current, _past = trip_selectors.split_by_date(list(trip_selectors.trips_for(user)))
    for trip in current:
        if trip_selectors.membership_of(user, trip).can_edit:
            days = itinerary.trip_days(trip)
            return {"trip": trip, "days": [(day, cities) for day, cities in days.items()]}
    return None


@login_required
@require_http_methods(["GET", "POST"])
def place_detail(request, pk):
    saved = selectors.saved_place_for(request.user, pk)
    form = DetailsForm(
        request.POST or None,
        initial={
            "category": saved.category,
            "must_see": saved.must_see,
            "tags": ", ".join(saved.tags),
            "note": saved.note,
            "version": saved.version,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_details(request.user, saved, **form.cleaned_data)
        except services.PlaceError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Saved."))
            return redirect("places:detail", pk=saved.pk)
    place = saved.place
    if request.method == "GET":
        # Looked up once per place, the first time anyone opens it; quick to skip after that.
        wiki.enrich(place)
    text, source_url, text_language = place.description()
    return render(
        request,
        "places/detail.html",
        {
            "saved": saved,
            "place": place,
            "form": form,
            "statuses": services.CHOOSABLE_STATUSES,
            "description": text,
            "description_url": source_url,
            "description_language": text_language,
            "can_set_position": services.can_set_position(saved),
            "ratings_on": ratings.enabled(),
            "plan": _plan_choices(request.user),
            "position_form": PositionForm(
                initial={
                    "coordinates": f"{place.lat}, {place.lon}" if place.has_location else "",
                    "locality": place.locality,
                    "version": saved.version,
                }
            ),
        },
    )


@login_required
@require_POST
def place_position(request, pk):
    """Set where a place kept from Google Maps or added by hand is, and in which city."""
    saved = selectors.saved_place_for(request.user, pk)
    form = PositionForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Something went wrong. Please try again."))
    else:
        try:
            services.set_position(request.user, saved, **form.cleaned_data)
        except services.PlaceError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, _("Position saved."))
    return redirect(f"{reverse('places:detail', args=[pk])}#position-title")


@login_required
@require_http_methods(["GET", "POST"])
def place_locate(request, pk):
    """Find a saved place on the map, and use the map's place instead: it brings the position,
    address and opening hours, and fixes an import that matched the wrong place."""
    saved = selectors.saved_place_for(request.user, pk)
    place = saved.place
    data = request.POST if request.method == "POST" else request.GET
    # It opens already searching for the place's name.
    form = SearchForm(data if "q" in data else {"q": place.display_name, "near": place.locality})
    results, error = [], None
    if form.is_valid():
        results, error = _search(request, form)
    if request.method == "POST":
        found = next(
            (
                r
                for r in results
                if r.osm_type == request.POST.get("osm_type")
                and str(r.osm_id) == request.POST.get("osm_id")
            ),
            None,
        )
        if found is None:
            messages.error(
                request, error or _("That place couldn't be found again. Please search again.")
            )
            return redirect("places:locate", pk=pk)
        kept = services.rehome(saved, found, google_url=place.google_maps_url)
        messages.success(request, _("Now linked to the map's place."))
        return redirect("places:detail", pk=kept.pk)
    return render(
        request,
        "places/locate.html",
        {
            "saved": saved,
            "place": place,
            "form": form,
            "results": results,
            "searched": form.is_bound and form.is_valid(),
            "error": error,
        },
    )


RATINGS_AT_ONCE = 20


def _visible(user, pk):
    """The person's own saved place, or one someone on a trip with them shares; else 404."""
    found = SavedPlace.objects.filter(pk=pk, user=user).select_related("place").first()
    if found is not None:
        return found
    shared = trip_selectors.shared_with(user, pk)
    if shared is None:
        raise Http404
    return shared[0]


def _rating_or_none(place):
    try:
        return ratings.for_place(place), False
    except ratings.Unavailable:
        return None, True


@login_required
def place_rating(request, pk):
    """A place's Google rating, loaded after its page so the page never waits for Google."""
    saved = _visible(request.user, pk)
    rating, failed = None, not ratings.enabled()
    if not failed and _within_limit(request, "rating"):
        rating, failed = _rating_or_none(saved.place)
    return render(
        request, "places/_rating.html", {"rating": rating, "failed": failed, "saved": saved}
    )


@login_required
def place_ratings(request):
    """Google ratings for the places shown in the list, each swapped into its own row."""
    ids = [int(value) for value in request.GET.getlist("id") if value.isdigit()][:RATINGS_AT_ONCE]
    found = []
    stopped = not ratings.enabled() or not _within_limit(request, "rating")
    for saved in (
        selectors.saved_places_for(request.user).filter(pk__in=ids).select_related("place")
    ):
        if stopped:
            break
        rating, stopped = _rating_or_none(saved.place)
        found.append((saved, rating))
    return render(
        request,
        "places/_ratings.html",
        {"found": found, "stopped": stopped, "left": ratings.left_today()},
    )


@login_required
def place_card(request, pk):
    """Photo, rating and description of a place, for its sheet on the map."""
    saved = _visible(request.user, pk)
    place = saved.place
    wiki.enrich(place)
    text, source_url, text_language = place.description()
    return render(
        request,
        "places/_card.html",
        {
            "saved": saved,
            "place": place,
            "description": text,
            "description_url": source_url,
            "description_language": text_language,
            "ratings_on": ratings.enabled(),
        },
    )


def _map_view(data):
    """The map's visible area as (west, south, east, north), or None if it can't be read."""
    try:
        west, south, east, north = (
            round(float(data.get(name, "")), 2) for name in ("west", "south", "east", "north")
        )
    except ValueError:
        return None
    if not (-180 <= west <= 180 and -180 <= east <= 180 and -90 <= south < north <= 90):
        return None
    return west, south, east, north


def _map_results(request, data):
    text = data.get("q", "").strip()[:200]
    if not text:
        return [], None
    if not _within_limit(request, "search"):
        return [], _("Too many searches in a short time. Please wait a minute.")
    try:
        found = osm.search(text, language=get_language(), view=_map_view(data))
        return wiki.with_names(found), None
    except osm.SearchUnavailable:
        return [], _("Search isn't available right now. Please try again later.")


@login_required
def map_search(request):
    """OpenStreetMap places for the map's search bar, nearest to what's on screen first."""
    results, error = _map_results(request, request.GET)
    mine = dict(
        selectors.saved_places_for(request.user)
        .filter(place__osm_id__in=[r.osm_id for r in results])
        .values_list("place__osm_id", "pk")
    )
    return JsonResponse(
        {
            "error": error,
            "results": [
                {
                    "osm_type": r.osm_type,
                    "osm_id": r.osm_id,
                    "name": localized_name(r.name, r.name_el, r.name_en),
                    "category": r.category,
                    "category_label": Category(r.category).label,
                    "locality": r.locality,
                    "address": r.address,
                    "lat": r.lat,
                    "lon": r.lon,
                    "saved_id": mine.get(r.osm_id),
                }
                for r in results
            ],
        }
    )


@login_required
@require_POST
def map_save(request):
    """Save a place found from the map's search bar. The search runs again (from the cache), so
    what's saved is what the map says, not whatever the browser sent."""
    results, error = _map_results(request, request.POST)
    found = next(
        (
            r
            for r in results
            if r.osm_type == request.POST.get("osm_type")
            and str(r.osm_id) == request.POST.get("osm_id")
        ),
        None,
    )
    if found is None:
        return JsonResponse(
            {"error": error or _("That place couldn't be found again. Please search again.")}
        )
    saved, _created = services.save_from_osm(request.user, found)
    return JsonResponse({"id": saved.pk, "url": reverse("places:detail", args=[saved.pk])})


def _point(data):
    try:
        lat, lon = float(data.get("lat", "")), float(data.get("lon", ""))
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return round(lat, 6), round(lon, 6)


@login_required
def whats_here(request):
    """The named place at a spot held on the map, to suggest a name when saving it."""
    point = _point(request.GET)
    if point is None:
        raise Http404
    if not _within_limit(request, "search"):
        return JsonResponse({"name": ""})
    try:
        found = osm.reverse(*point, language=get_language())
    except osm.SearchUnavailable:
        return JsonResponse({"name": ""})
    if found is None:
        return JsonResponse({"name": ""})
    return JsonResponse(
        {
            "name": localized_name(found.name, found.name_el, found.name_en),
            "category": found.category,
            "locality": found.locality,
        }
    )


@login_required
@require_POST
def map_add(request):
    """Save a spot held on the map as a place to visit. When the map knows a named place there and
    its name was kept, that place is saved, with its hours, photo and description; otherwise the
    spot is saved by hand under the name given."""
    point = _point(request.POST)
    name = request.POST.get("name", "").strip()[:200]
    category = request.POST.get("category", "")
    if category not in Category.values:
        category = Category.OTHER
    if point is None or not name:
        return JsonResponse({"error": _("Give the place a name.")})
    found = None
    if request.POST.get("use_map") == "1":
        try:
            found = osm.reverse(*point, language=get_language())
        except osm.SearchUnavailable:
            found = None
    shown = found and localized_name(found.name, found.name_el, found.name_en)
    if found is not None and shown == name:
        saved, _created = services.save_from_osm(request.user, found)
        if saved.category != category:
            saved.category = category
            saved.save(update_fields=["category"])
    else:
        address, locality, country = osm.address_at(*point, language=get_language())
        saved = services.add_own_place(
            request.user,
            name=name,
            category=category,
            locality=locality,
            country=country,
            address=address,
            note="",
            lat=point[0],
            lon=point[1],
        )
    return JsonResponse({"id": saved.pk, "url": reverse("places:detail", args=[saved.pk])})


@login_required
@require_POST
def link_position(request):
    """Where a Google Maps link or pair of coordinates points, for a pin on the map."""
    text = request.POST.get("text", "")[:2000]
    if not _within_limit(request, "link"):
        return JsonResponse({"error": _("Too many tries in a short time. Please wait a minute.")})
    try:
        found = maplinks.position(text) if maplinks.find_link(text) else None
        lat, lon = found if found else services.parse_coordinates(text)
    except maplinks.Unavailable:
        return JsonResponse(
            {
                "error": _(
                    "That link couldn't be opened just now. Try again, or copy the numbers instead."
                )
            }
        )
    except services.PlaceError as error:
        return JsonResponse({"error": str(error)})
    return JsonResponse({"lat": lat, "lon": lon})


@login_required
def place_nearby(request, pk):
    """Notable sights around a saved place, loaded after the page so it never waits for them."""
    saved = selectors.saved_place_for(request.user, pk)
    if not _within_limit(request, "nearby"):
        return render(request, "places/_nearby.html", {"saved": saved, "unavailable": True})
    try:
        sights = nearby.around(saved.place, get_language())
    except nearby.Unavailable:
        return render(request, "places/_nearby.html", {"saved": saved, "unavailable": True})
    mine = dict(
        selectors.saved_places_for(request.user)
        .filter(place__wikidata__in=[s.wikidata for s in sights])
        .values_list("place__wikidata", "pk")
    )
    return render(
        request,
        "places/_nearby.html",
        {"saved": saved, "sights": [(sight, mine.get(sight.wikidata)) for sight in sights]},
    )


@login_required
@require_POST
def place_nearby_save(request, pk):
    """Save one of the sights shown, as Wikipedia described it (from the cache)."""
    saved = selectors.saved_place_for(request.user, pk)
    try:
        sight = nearby.find(saved.place, request.POST.get("wikidata", ""), get_language())
    except nearby.Unavailable:
        sight = None
    if sight is None:
        messages.error(request, _("That sight couldn't be found again. Please try later."))
        return redirect("places:detail", pk=saved.pk)
    new, created = services.save_sight(request.user, sight, locality=saved.place.locality)
    messages.success(
        request,
        _("Saved to your places.") if created else _("This place was already on your list."),
    )
    return redirect("places:detail", pk=new.pk)


@login_required
@require_POST
def place_status(request, pk):
    saved = selectors.saved_place_for(request.user, pk)
    form = StatusForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Something went wrong. Please try again."))
    else:
        try:
            saved = services.set_status(request.user, saved, **form.cleaned_data)
        except services.PlaceError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, saved.get_status_display())
    if request.POST.get("back") == "list":
        return redirect("places:list")
    return redirect("places:detail", pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def place_remove(request, pk):
    saved = selectors.saved_place_for(request.user, pk)
    form = VersionForm(request.POST or None, initial={"version": saved.version})
    if request.method == "POST" and form.is_valid():
        try:
            services.remove(request.user, saved, **form.cleaned_data)
        except services.PlaceError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Removed from your places."))
            return redirect("places:list")
    return render(request, "places/remove.html", {"saved": saved, "form": form})


LIST_FILTERS = ("status", "category", "city", "q")


@login_required
@require_POST
def remove_many(request):
    """Remove the places chosen on the list, then show the same list again."""
    ids = [value for value in request.POST.getlist("ids") if value.isdigit()]
    removed = services.remove_many(request.user, [int(value) for value in ids])
    if removed:
        messages.success(
            request,
            ngettext("%(count)s place removed.", "%(count)s places removed.", removed)
            % {"count": removed},
        )
    kept = {name: request.POST[name] for name in LIST_FILTERS if request.POST.get(name)}
    back = reverse("places:list")
    return redirect(f"{back}?{urlencode(kept)}" if kept else back)
