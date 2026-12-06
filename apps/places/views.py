from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.trips.selectors import split_by_date, stops_of, trips_for

from . import osm, selectors, services
from .forms import DetailsForm, OwnPlaceForm, SearchForm, StatusForm, VersionForm
from .models import Category


def _default_city(user):
    """Where the next or current trip starts, as a sensible place to search in."""
    current, _past = split_by_date(list(trips_for(user)))
    if not current:
        return ""
    stop = stops_of(current[0]).first()
    return stop.city.display_name if stop else ""


@login_required
def place_list(request):
    status = request.GET.get("status", "open")
    if status not in selectors.STATUS_FILTERS:
        status = "open"
    category = request.GET.get("category", "")
    if category not in Category.values:
        category = ""
    text = request.GET.get("q", "").strip()[:200]
    return render(
        request,
        "places/list.html",
        {
            "places": selectors.search_saved(
                request.user, status=status, category=category, text=text
            ),
            "status": status,
            "category": category,
            "text": text,
            "counts": selectors.counts_by_status(request.user),
            "categories": Category.choices,
        },
    )


def _search(request, form):
    """Run a search, or explain why it couldn't run."""
    try:
        return (
            osm.search(
                form.cleaned_data["q"], near=form.cleaned_data["near"], language=get_language()
            ),
            None,
        )
    except osm.SearchUnavailable:
        return [], _("Search isn't available right now. You can add the place by hand instead.")


@login_required
def place_search(request):
    form = SearchForm(request.GET or None, initial={"near": _default_city(request.user)})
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
    form = OwnPlaceForm(request.POST or None, initial={"locality": _default_city(request.user)})
    if request.method == "POST" and form.is_valid():
        saved = services.add_own_place(request.user, **form.cleaned_data)
        messages.success(request, _("Saved to your places."))
        return redirect("places:detail", pk=saved.pk)
    return render(request, "places/add.html", {"form": form})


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
    return render(
        request,
        "places/detail.html",
        {
            "saved": saved,
            "place": saved.place,
            "form": form,
            "statuses": services.CHOOSABLE_STATUSES,
        },
    )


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
