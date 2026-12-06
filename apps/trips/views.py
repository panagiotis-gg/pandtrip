from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from . import selectors, services
from .forms import NewTripForm, RenameTripForm, StopForm, VersionForm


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
    trip = selectors.trip_for(request.user, pk)
    return render(
        request,
        "trips/detail.html",
        {
            "trip": trip,
            "membership": selectors.membership_of(request.user, trip),
            "stops": selectors.stops_of(trip),
            "members": selectors.active_members(trip),
        },
    )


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
    if not selectors.membership_of(request.user, trip).is_owner:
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
    return render(request, "trips/stop_form.html", {"trip": trip, "form": form, "stop": stop})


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
