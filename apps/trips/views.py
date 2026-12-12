from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language, ngettext
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core import throttle
from apps.core.text import search_key
from apps.places import maplinks, ratings, wiki
from apps.places import services as place_services
from apps.places.models import SavedPlace
from apps.places.selectors import by_category, by_city, saved_places_for

from . import (
    calendar,
    itinerary,
    ordering,
    packing,
    phrases,
    routing,
    selectors,
    services,
    weather,
)
from .forms import (
    AddItemForm,
    EditItemForm,
    NewTripForm,
    RenameTripForm,
    StopForm,
    TransportForm,
    VersionForm,
)
from .models import ItineraryItem


def _editable_trip(user, pk):
    """The trip, if this user may change it. Viewers get 403, everyone else 404."""
    trip = selectors.trip_for(user, pk)
    membership = selectors.membership_of(user, trip)
    if not membership.can_edit:
        raise PermissionDenied
    return trip


@login_required
def trip_list(request):
    current, past = selectors.split_by_date(list(selectors.trips_for(request.user)))
    return render(request, "trips/list.html", {"current": current, "past": past})


@login_required
def trip_current(request):
    """The Trip tab: today's page of a trip under way, the next trip, or the list of trips."""
    current, _past = selectors.split_by_date(list(selectors.trips_for(request.user)))
    if not current:
        return redirect("trips:list")
    trip = current[0]
    today = timezone.localdate()
    if trip.starts_on <= today <= trip.ends_on:
        return redirect("trips:day", pk=trip.pk, day=today.isoformat())
    return redirect("trips:detail", pk=trip.pk)


@login_required
@require_http_methods(["GET", "POST"])
def trip_new(request):
    form = NewTripForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        trip = services.create_trip(
            request.user,
            name=form.cleaned_data["name"],
            language=get_language(),
            **form.stop_fields(),
        )
        messages.success(request, _("Trip created."))
        return redirect("trips:detail", pk=trip.pk)
    return render(request, "trips/new.html", {"form": form})


@login_required
def trip_detail(request, pk):
    """The trip's plan, its cities and the group's places; settings live on their own page."""
    trip = selectors.trip_for(request.user, pk)
    membership = selectors.membership_of(request.user, trip)
    return render(
        request,
        "trips/detail.html",
        {
            "trip": trip,
            "membership": membership,
            "shared_places": by_city(
                selectors.shared_places(trip, viewer=request.user, with_visited=True),
                no_city=_("Without a city"),
            ),
            "stops": selectors.stops_of(trip),
            "days": _plan_overview(trip),
            "weather_text": weather.text(),
            "packing_count": trip.packing.count(),
            "packed_count": trip.packing.filter(packed=True).count(),
            "has_phrases": bool(
                phrases.for_trip(selectors.stops_of(trip), own_language=get_language())
            ),
            "add_day": min(max(timezone.localdate(), trip.starts_on), trip.ends_on),
            "missing_maps": [stop for stop in selectors.stops_of(trip) if not stop.offline_map_at],
        },
    )


@login_required
def trip_tools(request, pk):
    """What's set once or rarely: people, sharing, offline maps, calendar, story, summary."""
    trip = selectors.trip_for(request.user, pk)
    membership = selectors.membership_of(request.user, trip)
    invite_url = None
    if membership.can_edit:
        token = services.invite_token(request.user, trip)
        invite_url = request.build_absolute_uri(reverse("trips:join", args=[token]))
    calendar_url, webcal_url = _calendar_urls(request, membership)
    return render(
        request,
        "trips/tools.html",
        {
            "trip": trip,
            "membership": membership,
            "invite_url": invite_url,
            "members": selectors.active_members(trip),
            "calendar_url": calendar_url,
            "webcal_url": webcal_url,
            "story_url": request.build_absolute_uri(reverse("trips:story", args=[trip.story_token]))
            if trip.story_token
            else None,
            "missing_maps": [stop for stop in selectors.stops_of(trip) if not stop.offline_map_at],
            "push_enabled": settings.PUSH_ENABLED,
            "vapid_public_key": settings.VAPID_PUBLIC_KEY,
        },
    )


def _plan_overview(trip):
    """Each day with its cities, how many stops it has, and how many don't fit."""
    items = list(trip.items.select_related("place"))
    stops = list(selectors.stops_of(trip))
    overview = []
    for day, cities in itinerary.trip_days(trip).items():
        todays = [item for item in items if item.date == day]
        itinerary.refresh_legs(todays)
        warnings = itinerary.day_warnings(todays)
        overview.append(
            {
                "date": day,
                "cities": cities,
                "count": len(todays),
                "problems": sum(1 for found in warnings.values() if found),
                "weather": weather.day_spot(cities, stops, todays),
            }
        )
    return overview


@login_required
@require_http_methods(["GET", "POST"])
def trip_rename(request, pk):
    trip = _editable_trip(request.user, pk)
    form = RenameTripForm(
        request.POST or None, initial={"name": trip.name, "version": trip.version}
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.rename_trip(request.user, trip, **form.cleaned_data)
        except services.TripError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Trip saved."))
            return redirect("trips:detail", pk=trip.pk)
    return render(request, "trips/rename.html", {"trip": trip, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def trip_delete(request, pk):
    trip = selectors.trip_for(request.user, pk)
    if not selectors.membership_of(request.user, trip).can_edit:
        raise PermissionDenied
    form = VersionForm(request.POST or None, initial={"version": trip.version})
    if request.method == "POST" and form.is_valid():
        try:
            services.delete_trip(request.user, trip, **form.cleaned_data)
        except services.TripError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Trip deleted."))
            return redirect("trips:list")
    return render(request, "trips/delete.html", {"trip": trip, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def stop_add(request, pk):
    trip = _editable_trip(request.user, pk)
    form = StopForm(request.POST or None, initial={"starts_on": trip.ends_on})
    if request.method == "POST" and form.is_valid():
        services.add_stop(request.user, trip, language=get_language(), **form.stop_fields())
        messages.success(request, _("City added."))
        return redirect("trips:detail", pk=trip.pk)
    return render(request, "trips/stop_form.html", {"trip": trip, "form": form, "stop": None})


@login_required
@require_http_methods(["GET", "POST"])
def stop_edit(request, pk, stop_pk):
    trip = _editable_trip(request.user, pk)
    stop = get_object_or_404(selectors.stops_of(trip), pk=stop_pk)
    form = StopForm(
        request.POST or None,
        initial={
            "city_name": stop.city.display_name,
            "country": stop.city.country,
            "starts_on": stop.starts_on,
            "ends_on": stop.ends_on,
            "version": stop.version,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_stop(
                request.user,
                stop,
                version=form.cleaned_data["version"],
                language=get_language(),
                **form.stop_fields(),
            )
        except services.TripError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("City saved."))
            return redirect("trips:detail", pk=trip.pk)
    share_url = (
        request.build_absolute_uri(reverse("trips:city_shared", args=[stop.share_token]))
        if stop.share_token
        else ""
    )
    return render(
        request,
        "trips/stop_form.html",
        {"trip": trip, "form": form, "stop": stop, "share_url": share_url},
    )


@login_required
@require_POST
def stop_remove(request, pk, stop_pk):
    trip = _editable_trip(request.user, pk)
    stop = get_object_or_404(selectors.stops_of(trip), pk=stop_pk)
    form = VersionForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Something went wrong. Please try again."))
    else:
        try:
            services.remove_stop(request.user, stop, **form.cleaned_data)
        except services.TripError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, _("City removed."))
    return redirect("trips:detail", pk=trip.pk)


# The day-by-day plan


def _day_or_404(trip, day_text):
    try:
        day = date.fromisoformat(day_text)
    except ValueError as error:
        raise Http404 from error
    days = itinerary.trip_days(trip)
    if day not in days:
        raise Http404
    return day, days


def _open_saved_places(user, cities):
    """The person's places still to visit, those in the day's cities first."""
    places = list(
        saved_places_for(user)
        .filter(status__in=SavedPlace.OPEN_STATUSES)
        .order_by("place__locality", "place__name")
    )
    keys = [search_key(city.name_el, city.name_en) for city in cities]

    def in_city(saved):
        locality = search_key(saved.place.locality)
        return bool(locality) and any(locality in key for key in keys)

    for saved in places:
        saved.shared_by = ""
    return sorted(places, key=lambda saved: (not in_city(saved), saved.place.display_name))


def _shared_choice(saved):
    saved.shared_by = saved.user.display_name
    return saved


def _legs(items):
    """For each stop after the first: how to get there, with links. {item id: details}."""
    legs = {}
    planned = [item for item in items if item.status != item.Status.SKIPPED]
    for previous, item in zip(planned, planned[1:], strict=False):
        if item.place is None:
            continue
        legs[item.pk] = {
            "directions": routing.directions_url(item.travel_mode, previous.place, item.place),
            "ride": routing.ride_url(item.place) if item.travel_mode == routing.Mode.RIDE else None,
            "estimated": item.leg_source == routing.SOURCE_ESTIMATE,
            "transit": item.travel_mode == routing.Mode.TRANSIT,
        }
    return legs


def _next_start(items):
    if not items:
        return time(10, 0)
    return items[-1].ends_at


@login_required
@require_http_methods(["GET", "POST"])
def day_detail(request, pk, day):
    trip = selectors.trip_for(request.user, pk)
    day, days = _day_or_404(trip, day)
    membership = selectors.membership_of(request.user, trip)
    items = list(trip.items.filter(date=day).select_related("place", "saved_place"))
    itinerary.refresh_legs(items)
    choices = _open_saved_places(request.user, days[day])
    if membership.can_edit:
        shared = selectors.shared_places(trip, viewer=request.user)
        choices += [_shared_choice(saved) for saved in shared]
    form = AddItemForm(
        request.POST or None,
        saved_places=SavedPlace.objects.filter(pk__in=[s.pk for s in choices]),
        initial={"starts_at": _next_start(items)},
    )
    if request.method == "POST":
        if not membership.can_edit:
            raise PermissionDenied
        if form.is_valid():
            data = form.cleaned_data
            ends_at = (
                data["ends_at"]
                or (
                    datetime.combine(day, data["starts_at"])
                    + timedelta(minutes=itinerary.default_minutes(data["saved_place"]))
                ).time()
            )
            try:
                itinerary.add_item(
                    request.user,
                    trip,
                    date=day,
                    starts_at=data["starts_at"],
                    ends_at=ends_at,
                    saved_place=data["saved_place"],
                    title=data["title"],
                    note=data["note"],
                )
            except services.TripError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, _("Added to the plan."))
                return redirect("trips:day", pk=trip.pk, day=day.isoformat())
    # Keep the dropdown in the "this city first" order; places from the others say whose they are.
    label = form.fields["saved_place"].label_from_instance
    form.fields["saved_place"].choices = [("", form.fields["saved_place"].empty_label)] + [
        (saved.pk, f"{label(saved)} · {saved.shared_by}" if saved.shared_by else label(saved))
        for saved in choices
    ]
    day_list = list(days)
    index = day_list.index(day)
    return render(
        request,
        "trips/day.html",
        {
            "trip": trip,
            "day": day,
            "cities": days[day],
            "items": items,
            "legs": _legs(items),
            "modes": routing.Mode.choices,
            "warnings": itinerary.day_warnings(items),
            "suggestions": by_category(
                itinerary.suggestions(choices, items, days[day]), saved=lambda s: s.saved
            )
            if membership.can_edit
            else [],
            "membership": membership,
            "form": form,
            "weather": weather.day_spot(days[day], list(selectors.stops_of(trip)), items),
            "journal": trip.journal.filter(date=day).select_related("updated_by").first(),
            "can_reorder": membership.can_edit
            and sum(1 for item in items if ordering.movable(item)) >= 2,
            "weather_text": weather.text(),
            "previous_day": day_list[index - 1] if index else None,
            "next_day": day_list[index + 1] if index + 1 < len(day_list) else None,
            "day_strip": [
                {"date": other, "cities": days[other], "current": other == day}
                for other in day_list
            ],
            "transport_kinds": [
                (value, label) for value, label in ItineraryItem.Kind.choices if value != "stop"
            ],
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def day_order(request, pk, day):
    """The day's stops in the order with the least travel, to look at before saving it."""
    trip = _editable_trip(request.user, pk)
    day, days = _day_or_404(trip, day)
    items = list(trip.items.filter(date=day).select_related("place"))
    proposal = ordering.propose(items, stay=ordering.stay_for(trip, day, days[day]))
    if request.method == "POST":
        versions = {}
        for key, value in request.POST.items():
            if key.startswith("v-"):
                try:
                    versions[int(key[2:])] = int(value)
                except ValueError as error:
                    raise Http404 from error
        try:
            ordering.apply(request.user, trip, proposal, versions)
        except services.TripError as error:
            messages.error(request, str(error))
            return redirect("trips:day_order", pk=trip.pk, day=day.isoformat())
        messages.success(request, _("The day is in its new order."))
        return redirect("trips:day", pk=trip.pk, day=day.isoformat())
    return render(
        request,
        "trips/order.html",
        {"trip": trip, "day": day, "proposal": proposal, "items": items},
    )


def _editable_item(user, pk, item_pk):
    trip = _editable_trip(user, pk)
    return trip, get_object_or_404(trip.items.select_related("place"), pk=item_pk)


def _transport_initial(item):
    return {
        name: getattr(item, name)
        for name in (
            "kind",
            "reference",
            "origin",
            "destination",
            "starts_at",
            "ends_at",
            "buffer_minutes",
            "access_minutes",
            "exit_minutes",
            "travel_mode",
            "note",
        )
    } | {"date": item.date.isoformat()}


@login_required
@require_POST
def add_place(request):
    """Put a saved place on a day of a trip, at the day's next free time. Used from the place's
    own page, so it returns there."""
    trip_id, saved_id = request.POST.get("trip", ""), request.POST.get("saved_place", "")
    if not (trip_id.isdigit() and saved_id.isdigit()):
        raise Http404
    trip = _editable_trip(request.user, int(trip_id))
    day, _days = _day_or_404(trip, request.POST.get("day", ""))
    saved = get_object_or_404(saved_places_for(request.user), pk=int(saved_id))
    items = list(trip.items.filter(date=day).exclude(status="skipped"))
    starts_at = _next_start(items)
    ends_at = (
        datetime.combine(day, starts_at) + timedelta(minutes=itinerary.default_minutes(saved))
    ).time()
    if ends_at < starts_at:
        ends_at = time(23, 59)
    try:
        itinerary.add_item(
            request.user, trip, date=day, starts_at=starts_at, ends_at=ends_at, saved_place=saved
        )
    except services.TripError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            _("Added to %(day)s at %(time)s.")
            % {"day": date_format(day, "l j"), "time": starts_at.strftime("%H:%M")},
        )
    return redirect("places:detail", pk=saved.pk)


@login_required
@require_http_methods(["GET", "POST"])
def transport_add(request, pk, day):
    """Add a flight, train, ferry or coach to a day."""
    trip = _editable_trip(request.user, pk)
    day, days = _day_or_404(trip, day)
    form = TransportForm(
        request.POST or None,
        days=days,
        initial={
            "date": day.isoformat(),
            "kind": request.GET.get("kind", "flight"),
            "travel_mode": routing.Mode.RIDE,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            data = {k: v for k, v in form.cleaned_data.items() if k != "version"}
            item = itinerary.add_transport(request.user, trip, **data)
        except services.TripError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Added to the plan."))
            return redirect(
                f"{reverse('trips:day', args=[trip.pk, item.date.isoformat()])}#item-{item.pk}"
            )
    return render(request, "trips/transport_form.html", {"trip": trip, "day": day, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def item_edit(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    if item.is_transport:
        form = TransportForm(
            request.POST or None,
            days=itinerary.trip_days(trip),
            initial=_transport_initial(item) | {"version": item.version},
        )
        if request.method == "POST" and form.is_valid():
            try:
                data = dict(form.cleaned_data)
                itinerary.update_transport(
                    request.user, item, version=data.pop("version") or 0, **data
                )
            except services.TripError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, _("Saved."))
                return redirect("trips:day", pk=trip.pk, day=form.cleaned_data["date"].isoformat())
        return render(
            request,
            "trips/transport_form.html",
            {"trip": trip, "day": item.date, "item": item, "form": form},
        )
    form = EditItemForm(
        request.POST or None,
        days=itinerary.trip_days(trip),
        has_place=item.place_id is not None,
        initial={
            "date": item.date.isoformat(),
            "starts_at": item.starts_at,
            "ends_at": item.ends_at,
            "title": item.title,
            "note": item.note,
            "version": item.version,
        },
    )
    if request.method == "POST" and form.is_valid():
        data = {"title": item.title, **form.cleaned_data}
        try:
            itinerary.update_item(request.user, item, **data)
        except services.TripError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, _("Saved."))
            return redirect("trips:day", pk=trip.pk, day=data["date"].isoformat())
    return render(request, "trips/item_form.html", {"trip": trip, "item": item, "form": form})


@login_required
@require_POST
def item_done(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    if form.is_valid():
        try:
            itinerary.set_done(
                request.user, item, done=request.POST.get("done") == "1", **form.cleaned_data
            )
        except services.TripError as error:
            messages.error(request, str(error))
    return redirect("trips:day", pk=trip.pk, day=item.date.isoformat())


@login_required
@require_POST
def item_remove(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    if form.is_valid():
        try:
            itinerary.remove_item(request.user, item, **form.cleaned_data)
        except services.TripError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, _("Removed from the plan."))
    return redirect("trips:day", pk=trip.pk, day=item.date.isoformat())


@login_required
@require_POST
def item_mode(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    if form.is_valid():
        try:
            itinerary.set_mode(
                request.user, item, mode=request.POST.get("mode", ""), **form.cleaned_data
            )
        except services.TripError as error:
            messages.error(request, str(error))
    return redirect(
        reverse("trips:day", args=[trip.pk, item.date.isoformat()]) + f"#item-{item.pk}"
    )


@login_required
@require_POST
def stop_offline_map(request, pk, stop_pk):
    """Someone says they've downloaded this city in Google Maps, so the reminder can go."""
    trip = selectors.trip_for(request.user, pk)
    stop = get_object_or_404(selectors.stops_of(trip), pk=stop_pk)
    services.mark_offline_map(request.user, stop, done=request.POST.get("done") == "1")
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#offline-maps")


@login_required
@require_POST
def item_skip(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    if form.is_valid():
        try:
            itinerary.skip_item(request.user, item, **form.cleaned_data)
        except services.TripError as error:
            messages.error(request, str(error))
        else:
            if item.saved_place_id:
                days = ", ".join(
                    date_format(day, "D j M")
                    for day in itinerary.free_days(trip, excluding=item.date)
                )
                messages.success(
                    request,
                    _("Skipped. It's back on your list to visit. Quieter days: %(days)s")
                    % {"days": days}
                    if days
                    else _("Skipped. It's back on your list to visit."),
                )
            else:
                messages.success(request, _("Skipped."))
    return redirect(
        reverse("trips:day", args=[trip.pk, item.date.isoformat()]) + f"#item-{item.pk}"
    )


@login_required
@require_POST
def item_restore(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    if form.is_valid():
        try:
            itinerary.restore_item(request.user, item, **form.cleaned_data)
        except services.TripError as error:
            messages.error(request, str(error))
    return redirect(
        reverse("trips:day", args=[trip.pk, item.date.isoformat()]) + f"#item-{item.pk}"
    )


@login_required
@require_POST
def item_delay(request, pk, item_pk):
    trip, item = _editable_item(request.user, pk, item_pk)
    form = VersionForm(request.POST)
    try:
        minutes = int(request.POST.get("minutes", ""))
    except ValueError:
        minutes = 0
    if form.is_valid():
        try:
            moved = itinerary.delay_from(request.user, item, minutes=minutes, **form.cleaned_data)
        except services.TripError as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                ngettext(
                    "Moved %(count)s stop by %(minutes)s minutes.",
                    "Moved %(count)s stops by %(minutes)s minutes.",
                    len(moved),
                )
                % {"count": len(moved), "minutes": minutes},
            )
    return redirect(
        reverse("trips:day", args=[trip.pk, item.date.isoformat()]) + f"#item-{item.pk}"
    )


@login_required
@require_POST
def morning_summary(request, pk):
    """Switch this person's morning summary for this trip on or off."""
    trip = selectors.trip_for(request.user, pk)
    on = request.POST.get("on") == "1"
    services.set_morning_summary(request.user, trip, on=on)
    messages.success(request, _("Morning summary on.") if on else _("Morning summary off."))
    return redirect("trips:tools", pk=trip.pk)


# Inviting people


@login_required
@require_http_methods(["GET", "POST"])
def trip_join(request, token):
    """Where the shared link leads. Someone signed out signs in first and comes back here."""
    trip = services.trip_for_invite(token)
    if trip is None:
        return render(request, "trips/join_invalid.html", status=404)
    if selectors.membership_of(request.user, trip):
        return redirect("trips:detail", pk=trip.pk)
    if request.method == "POST":
        try:
            trip, joined = services.join_trip(request.user, token)
        except services.TripError:
            return render(request, "trips/join_invalid.html", status=404)
        if joined:
            messages.success(request, _("You joined the trip."))
        return redirect("trips:detail", pk=trip.pk)
    return render(
        request,
        "trips/join.html",
        {
            "trip": selectors.with_dates(trip),
            "owner": trip.created_by,
            "people": selectors.active_members(trip).count(),
        },
    )


@login_required
@require_POST
def invite_renew(request, pk):
    trip = selectors.trip_for(request.user, pk)
    try:
        services.renew_invite_token(request.user, trip)
    except services.TripError as error:
        raise PermissionDenied(str(error)) from error
    messages.success(request, _("New link made. The old one doesn't work any more."))
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#people")


@login_required
@require_POST
def member_remove(request, pk, member_pk):
    trip = selectors.trip_for(request.user, pk)
    if not selectors.membership_of(request.user, trip).can_edit:
        raise PermissionDenied
    try:
        member = services.remove_member(request.user, trip, member_pk)
    except services.TripError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            _("%(name)s was removed from the trip.") % {"name": member.user.display_name},
        )
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#people")


@login_required
@require_POST
def trip_leave(request, pk):
    trip = selectors.trip_for(request.user, pk)
    try:
        services.leave_trip(request.user, trip)
    except services.TripError as error:
        messages.error(request, str(error))
        return redirect("trips:detail", pk=trip.pk)
    messages.success(request, _("You left the trip."))
    return redirect("trips:list")


# Places the others on the trip saved in its cities


@login_required
@require_POST
def share_places(request, pk):
    """Switch sharing this person's saved places with the trip on or off."""
    trip = selectors.trip_for(request.user, pk)
    on = request.POST.get("on") == "1"
    services.set_share_places(request.user, trip, on=on)
    messages.success(
        request,
        _("Your places in this trip's cities show to the others.")
        if on
        else _("Your places stay private."),
    )
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#sharing")


def _shared_or_404(user, pk, saved_pk):
    trip = selectors.trip_for(user, pk)
    saved = selectors.shared_place(user, trip, saved_pk)
    if saved is None:
        raise Http404
    return trip, saved


@login_required
def shared_place(request, pk, saved_pk):
    trip, saved = _shared_or_404(request.user, pk, saved_pk)
    place = saved.place
    wiki.enrich(place)
    text, source_url, text_language = place.description()
    membership = selectors.membership_of(request.user, trip)
    days = itinerary.trip_days(trip)
    # The days spent in the place's city come first in the choice of day.
    in_city = [
        day
        for day, cities in days.items()
        if selectors.in_cities(place, [search_key(c.name_el, c.name_en) for c in cities])
    ]
    return render(
        request,
        "trips/shared_place.html",
        {
            "trip": trip,
            "saved": saved,
            "place": place,
            "membership": membership,
            "days": in_city or list(days),
            "description": text,
            "description_url": source_url,
            "description_language": text_language,
            "ratings_on": ratings.enabled(),
        },
    )


@login_required
@require_POST
def shared_place_plan(request, pk, saved_pk):
    """Put a place someone else shared on a day, at the day's next free time."""
    trip, saved = _shared_or_404(request.user, pk, saved_pk)
    if not selectors.membership_of(request.user, trip).can_edit:
        raise PermissionDenied
    day, _days = _day_or_404(trip, request.POST.get("day", ""))
    items = list(trip.items.filter(date=day).exclude(status="skipped"))
    starts_at = _next_start(items)
    ends_at = (
        datetime.combine(day, starts_at) + timedelta(minutes=itinerary.default_minutes(saved))
    ).time()
    if ends_at < starts_at:
        ends_at = time(23, 59)
    try:
        itinerary.add_item(
            request.user, trip, date=day, starts_at=starts_at, ends_at=ends_at, saved_place=saved
        )
    except services.TripError as error:
        messages.error(request, str(error))
        return redirect("trips:shared_place", pk=trip.pk, saved_pk=saved.pk)
    messages.success(
        request,
        _("Added to %(day)s at %(time)s.")
        % {"day": date_format(day, "l j"), "time": starts_at.strftime("%H:%M")},
    )
    return redirect("trips:day", pk=trip.pk, day=day.isoformat())


@login_required
@require_POST
def shared_place_status(request, pk, saved_pk):
    """Mark a place someone else shared as visited, or back to want to go, for the whole group."""
    trip, saved = _shared_or_404(request.user, pk, saved_pk)
    if not selectors.membership_of(request.user, trip).can_edit:
        raise PermissionDenied
    try:
        version = int(request.POST.get("version", ""))
    except ValueError:
        version = -1
    try:
        saved = place_services.set_shared_status(
            request.user, saved, version=version, status=request.POST.get("status", "")
        )
    except place_services.PlaceError as error:
        messages.error(request, str(error))
    else:
        visited = saved.status == SavedPlace.Status.VISITED
        messages.success(request, _("Been there") if visited else _("Not visited yet"))
    return redirect("trips:shared_place", pk=trip.pk, saved_pk=saved.pk)


@login_required
@require_POST
def shared_place_save(request, pk, saved_pk):
    """Keep a place someone else shared on this person's own list too."""
    _trip, saved = _shared_or_404(request.user, pk, saved_pk)
    mine, _created = place_services.save_copy(request.user, saved)
    messages.success(request, _("Saved to your places."))
    return redirect("places:detail", pk=mine.pk)


# Where the group stays in each city


LINK_READS_PER_MINUTE = 10


def _stay_point(request):
    """The stay's position: numbers from the map, or a Google Maps link or typed numbers."""
    if request.POST.get("lat") and request.POST.get("lon"):
        try:
            return float(request.POST["lat"]), float(request.POST["lon"])
        except ValueError as error:
            raise place_services.PlaceError(_("That position isn't on the map.")) from error
    text = request.POST.get("location", "")[:2000].strip()
    if not text:
        raise place_services.PlaceError(_("Paste a Google Maps link, or the numbers of the spot."))
    if maplinks.find_link(text):
        key = f"link:{request.user.pk}"
        if not throttle.allow(key, limit=LINK_READS_PER_MINUTE, window_seconds=60):
            busy = _("Too many tries in a short time. Please wait a minute.")
            raise place_services.PlaceError(busy)
        try:
            found = maplinks.position(text)
        except maplinks.Unavailable as error:
            raise place_services.PlaceError(
                _("That link couldn't be opened just now. Try again, or copy the numbers instead.")
            ) from error
        if found:
            return found
    return place_services.parse_coordinates(text)


@login_required
@require_POST
def stop_stay(request, pk, stop_pk):
    """Set or clear where the group stays in a city, from the map or from the city's page."""
    trip = _editable_trip(request.user, pk)
    stop = get_object_or_404(selectors.stops_of(trip), pk=stop_pk)
    from_map = request.POST.get("via") == "map"
    try:
        if request.POST.get("clear") == "1":
            services.clear_stay(request.user, stop)
            done = _("Stay removed.")
        else:
            renaming = stop.has_stay and not (
                request.POST.get("location", "").strip() or request.POST.get("lat")
            )
            lat, lon = (stop.stay_lat, stop.stay_lon) if renaming else _stay_point(request)
            services.set_stay(
                request.user, stop, name=request.POST.get("name", ""), lat=lat, lon=lon
            )
            done = _("Stay saved for %(city)s.") % {"city": stop.city.display_name}
    except (place_services.PlaceError, services.TripError) as error:
        if from_map:
            return JsonResponse({"error": str(error)})
        messages.error(request, str(error))
        return redirect("trips:stop_edit", pk=trip.pk, stop_pk=stop.pk)
    if from_map:
        return JsonResponse({"ok": True, "stop_id": stop.pk, "message": done})
    messages.success(request, done)
    return redirect("trips:stop_edit", pk=trip.pk, stop_pk=stop.pk)


# Sharing one city's plan with someone visiting it later


@login_required
@require_POST
def city_share(request, pk, stop_pk):
    trip = _editable_trip(request.user, pk)
    stop = get_object_or_404(selectors.stops_of(trip), pk=stop_pk)
    if request.POST.get("off") == "1":
        services.stop_sharing_city(request.user, stop)
        messages.success(request, _("The link no longer works."))
    else:
        was_shared = bool(stop.share_token)
        services.share_city(request.user, stop, notes=request.POST.get("notes") == "1")
        messages.success(
            request, _("Sharing updated.") if was_shared else _("Link ready to share.")
        )
    return redirect(reverse("trips:stop_edit", args=[trip.pk, stop.pk]) + "#share")


def _shared_note(item, stop):
    """What the person who shared wrote: the stop's note, and their own note on the place. Other
    people's notes on their places are never shown."""
    parts = [item.note.strip()]
    saved = item.saved_place
    if saved is not None and saved.user_id == stop.shared_by_id and saved.note.strip():
        parts.append(saved.note.strip())
    return "\n".join(dict.fromkeys(part for part in parts if part))


@never_cache
def city_shared(request, token):
    """A city's plan, read-only, for anyone with the link: each day's stops, which were visited,
    and a Google Maps link for each place. No account needed."""
    stop = services.shared_city(token)
    if stop is None:
        response = render(request, "trips/shared_city_gone.html", status=404)
        response["X-Robots-Tag"] = "noindex"
        return response
    keys = [search_key(stop.city.name_el, stop.city.name_en)]
    other_days = set()
    for other in stop.trip.stops.exclude(pk=stop.pk):
        day = other.starts_on
        while day <= other.ends_on:
            other_days.add(day)
            day += timedelta(days=1)
    items = (
        stop.trip.items.filter(
            date__range=(stop.starts_on, stop.ends_on), kind=ItineraryItem.Kind.STOP
        )
        .exclude(status=ItineraryItem.Status.SKIPPED)
        .select_related("place", "saved_place")
    )
    days = {}
    for item in items:
        # A day shared with another city keeps only what's in this one.
        if item.date in other_days and not (item.place and selectors.in_cities(item.place, keys)):
            continue
        days.setdefault(item.date, []).append(
            {
                "item": item,
                "note": _shared_note(item, stop) if stop.share_notes else "",
                "category": item.saved_place.get_category_display()
                if item.saved_place
                else (item.place.get_category_display() if item.place else ""),
            }
        )
    response = render(
        request,
        "trips/shared_city.html",
        {
            "stop": stop,
            "days": sorted(days.items()),
            "visited": sum(
                1
                for entries in days.values()
                for entry in entries
                if entry["item"].status == ItineraryItem.Status.DONE
            ),
        },
    )
    response["X-Robots-Tag"] = "noindex"
    return response


# The trip in the phone's calendar


@login_required
@require_POST
def calendar_link(request, pk):
    trip = selectors.trip_for(request.user, pk)
    on = request.POST.get("on") == "1"
    services.calendar_link(request.user, trip, on=on)
    if not on:
        messages.success(request, _("The calendar link no longer works."))
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#calendar")


@never_cache
@require_GET
def calendar_feed(request, token):
    """The calendar a phone subscribes to. The secret link is all it needs: calendars can't log
    in. 404 once the person turns the link off or leaves the trip."""
    member = services.calendar_member(token)
    if member is None:
        raise Http404
    base_url = request.build_absolute_uri("/").rstrip("/")
    response = HttpResponse(
        calendar.build(member, base_url), content_type="text/calendar; charset=utf-8"
    )
    response["Content-Disposition"] = 'inline; filename="trip.ics"'
    response["X-Robots-Tag"] = "noindex"
    return response


def _calendar_urls(request, membership):
    if not membership.calendar_token:
        return None, None
    url = request.build_absolute_uri(
        reverse("trips:calendar_feed", args=[membership.calendar_token])
    )
    return url, "webcal://" + url.split("://", 1)[1]


# Packing list


@login_required
@require_http_methods(["GET", "POST"])
def packing_list(request, pk):
    trip = selectors.trip_for(request.user, pk)
    membership = selectors.membership_of(request.user, trip)
    if request.method == "POST":
        if not membership.can_edit:
            raise PermissionDenied
        template = request.POST.get("template")
        if template in packing.TEMPLATES:
            texts = packing.items_of(template)
        else:
            texts = request.POST.get("text", "").splitlines()
        added = services.add_packing(request.user, trip, texts)
        if not added and texts:
            messages.info(request, _("Already on the list."))
        return redirect(reverse("trips:packing", args=[trip.pk]) + "#add")
    items = list(trip.packing.all())
    return render(
        request,
        "trips/packing.html",
        {
            "trip": trip,
            "membership": membership,
            "items": items,
            "packed": sum(1 for item in items if item.packed),
            "templates": packing.choices(),
        },
    )


def _packing_item(request, pk, item_pk):
    trip = _editable_trip(request.user, pk)
    return get_object_or_404(trip.packing, pk=item_pk)


@login_required
@require_POST
def packing_toggle(request, pk, item_pk):
    item = _packing_item(request, pk, item_pk)
    packed = request.POST.get("packed") == "1"
    services.set_packed(request.user, item, packed=packed)
    if request.headers.get("X-Quiet"):
        return JsonResponse({"packed": packed})
    return redirect(reverse("trips:packing", args=[pk]) + f"#pack-{item.pk}")


@login_required
@require_POST
def packing_remove(request, pk, item_pk):
    item = _packing_item(request, pk, item_pk)
    services.remove_packing(request.user, item)
    return redirect("trips:packing", pk=pk)


@login_required
@require_POST
def packing_clear(request, pk):
    trip = _editable_trip(request.user, pk)
    services.clear_packed(request.user, trip)
    messages.success(request, _("Everything is unticked, ready for the way back."))
    return redirect("trips:packing", pk=pk)


# Journal and the trip's story


@login_required
@require_POST
def journal_save(request, pk, day):
    trip = _editable_trip(request.user, pk)
    day, _days = _day_or_404(trip, day)
    services.save_journal(request.user, trip, day, request.POST.get("text", ""))
    messages.success(request, _("Journal saved."))
    return redirect(reverse("trips:day", args=[trip.pk, day.isoformat()]) + "#journal")


@login_required
@require_POST
def story_share(request, pk):
    trip = _editable_trip(request.user, pk)
    on = request.POST.get("on") == "1"
    services.share_story(request.user, trip, on=on)
    messages.success(request, _("Link ready to share.") if on else _("The link no longer works."))
    return redirect(reverse("trips:tools", args=[trip.pk]) + "#story")


@never_cache
def trip_story(request, token):
    """The trip's story, read-only, for anyone with the link: each day's cities, the places the
    group went to and the journal. No notes on stops, no names of the people."""
    trip = services.shared_story(token)
    if trip is None:
        response = render(request, "trips/shared_city_gone.html", status=404)
        response["X-Robots-Tag"] = "noindex"
        return response
    trip = selectors.with_dates(trip)
    journal = {entry.date: entry.text for entry in trip.journal.all()}
    done = {}
    for item in trip.items.filter(
        status=ItineraryItem.Status.DONE, kind=ItineraryItem.Kind.STOP
    ).select_related("place"):
        done.setdefault(item.date, []).append(item)
    days = [
        {
            "number": number,
            "date": day,
            "cities": cities,
            "journal": journal.get(day, ""),
            "done": done.get(day, []),
        }
        for number, (day, cities) in enumerate(itinerary.trip_days(trip).items(), start=1)
    ]
    response = render(
        request,
        "trips/story.html",
        {
            "trip": trip,
            "stops": selectors.stops_of(trip),
            "days": [day for day in days if day["journal"] or day["done"]],
            "visited": sum(len(items) for items in done.values()),
        },
    )
    response["X-Robots-Tag"] = "noindex"
    return response


# Phrasebook and travel map


@login_required
def phrasebook(request, pk):
    trip = selectors.trip_for(request.user, pk)
    books = phrases.for_trip(selectors.stops_of(trip), own_language=get_language())
    return render(request, "trips/phrases.html", {"trip": trip, "books": books})


@login_required
def travels(request):
    countries = selectors.travels(request.user)
    points = [
        {"name": city["city"], "lat": city["lat"], "lon": city["lon"], "count": city["visited"]}
        for country in countries
        for city in country["cities"]
        if city["lat"] is not None
    ]
    return render(
        request,
        "trips/travels.html",
        {
            "countries": countries,
            "points": points,
            "city_count": sum(len(country["cities"]) for country in countries),
            "visited": sum(country["visited"] for country in countries),
        },
    )
