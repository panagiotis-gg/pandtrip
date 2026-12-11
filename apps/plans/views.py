from datetime import date, time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_http_methods, require_POST

from apps.core import throttle
from apps.trips import selectors as trip_selectors
from apps.trips.models import ItineraryItem
from apps.trips.services import TripError

from . import ai, builder, services
from .models import PlanDraft, PlanItem

# Each new plan reads a guide and may ask the AI, so a person can ask for a few an hour.
PLANS_PER_HOUR = 10


def _editable_stop(user, pk, stop_pk):
    trip = trip_selectors.trip_for(user, pk)
    if not trip_selectors.membership_of(user, trip).can_edit:
        raise Http404
    return get_object_or_404(trip_selectors.stops_of(trip), pk=stop_pk)


def _draft_for(user, draft_pk):
    draft = get_object_or_404(
        PlanDraft.objects.select_related("trip", "stop__city"),
        pk=draft_pk,
        status=PlanDraft.Status.DRAFT,
    )
    trip = trip_selectors.trip_for(user, draft.trip_id)
    if not trip_selectors.membership_of(user, trip).can_edit:
        raise Http404
    return draft


@login_required
@require_http_methods(["GET", "POST"])
def plan_start(request, pk, stop_pk):
    stop = _editable_stop(request.user, pk, stop_pk)
    open_draft = stop.plan_drafts.filter(status=PlanDraft.Status.DRAFT).first()
    if request.method == "POST":
        pace = request.POST.get("pace", PlanDraft.Pace.RELAXED)
        if pace not in PlanDraft.Pace.values:
            pace = PlanDraft.Pace.RELAXED
        if not throttle.allow(f"plan:{request.user.pk}", limit=PLANS_PER_HOUR, window_seconds=3600):
            messages.error(
                request, _("That's a lot of plans in a short time. Please try again later.")
            )
            return redirect("plans:start", pk=pk, stop_pk=stop_pk)
        try:
            draft = builder.build(request.user, stop, pace=pace)
        except builder.NoGuide:
            messages.error(
                request,
                _(
                    "No ideas could be found for this city. Add where you stay, or save a place "
                    "there, and try again."
                ),
            )
            return redirect("plans:start", pk=pk, stop_pk=stop_pk)
        if open_draft is not None:
            open_draft.delete()
        if ai.enabled() and not draft.by_ai:
            messages.info(
                request, _("The AI wasn't available, so these were picked by simpler rules.")
            )
        return redirect("plans:draft", draft_pk=draft.pk)
    return render(
        request,
        "plans/start.html",
        {
            "trip": stop.trip,
            "stop": stop,
            "open_draft": open_draft,
            "paces": PlanDraft.Pace.choices,
            "by_ai": ai.enabled(),
            "nights": (stop.ends_on - stop.starts_on).days,
            "saved_count": len(builder.saved_in(request.user, stop)),
        },
    )


def _booked(draft):
    """What the trip's plan already has on these days: shown in place, at its time, and never
    moved or replaced by the suggestions."""
    stop = draft.stop
    booked = list(
        draft.trip.items.filter(date__range=(stop.starts_on, stop.ends_on))
        .exclude(status=ItineraryItem.Status.SKIPPED)
        .select_related("place")
    )
    for item in booked:
        item.booked = True
    return booked


def _sections(draft):
    items = list(draft.items.select_related("saved_place__user"))
    booked = _booked(draft)
    days = []
    for day in builder.days_of(draft.stop):
        planned = [item for item in items if item.date == day.date]
        planned.sort(key=lambda item: (item.starts_at or time(0), item.position))
        entries = planned + [item for item in booked if item.date == day.date]
        entries.sort(key=lambda item: item.starts_at or time(0))
        days.append({"date": day.date, "light": day.light, "items": planned, "entries": entries})
    ideas = {slot: [] for slot in ("sight", "eat", "drink")}
    left_out = []
    for item in sorted((item for item in items if item.date is None), key=lambda i: -i.score):
        if item.saved_place_id:
            left_out.append(item)
            continue
        kind = (
            "sight"
            if item.slot == PlanItem.Slot.SIGHT
            else ("drink" if item.slot == PlanItem.Slot.DRINK else "eat")
        )
        ideas[kind].append(item)
    return days, ideas, left_out


@login_required
def draft_detail(request, draft_pk):
    draft = _draft_for(request.user, draft_pk)
    days, ideas, left_out = _sections(draft)
    planned = [item for day in days for item in day["items"]]
    saved_in_plan = sum(1 for item in planned if item.saved_place_id)
    return render(
        request,
        "plans/draft.html",
        {
            "draft": draft,
            "trip": draft.trip,
            "stop": draft.stop,
            "days": days,
            "ideas": [
                (_("Sights and things to do"), ideas["sight"]),
                (_("Food"), ideas["eat"]),
                (_("Drinks"), ideas["drink"]),
            ],
            "day_choices": [day["date"] for day in days],
            "count": len(planned),
            "planned": planned,
            "left_out": left_out,
            "saved_in_plan": saved_in_plan,
            "has_booked": any(len(day["entries"]) > len(day["items"]) for day in days),
            "saved_total": saved_in_plan + len(left_out),
        },
    )


def _item_for(request, draft_pk, item_pk):
    draft = _draft_for(request.user, draft_pk)
    return get_object_or_404(draft.items, pk=item_pk)


def _back(item_or_draft, day=None):
    draft = getattr(item_or_draft, "draft", item_or_draft)
    response = redirect("plans:draft", draft_pk=draft.pk)
    if day:
        response["Location"] += f"#day-{day.isoformat()}"
    return response


def _act(request, action):
    try:
        return action()
    except (services.PlanError, TripError) as error:
        messages.error(request, str(error))
        return None


@login_required
@require_POST
def item_remove(request, draft_pk, item_pk):
    item = _item_for(request, draft_pk, item_pk)
    day = item.date
    _act(request, lambda: services.remove(request.user, item))
    return _back(item, day)


@login_required
@require_POST
def item_swap(request, draft_pk, item_pk):
    item = _item_for(request, draft_pk, item_pk)
    day = item.date
    _act(request, lambda: services.swap(request.user, item))
    return _back(item, day)


@login_required
@require_POST
def item_day(request, draft_pk, item_pk):
    item = _item_for(request, draft_pk, item_pk)
    try:
        day = date.fromisoformat(request.POST.get("day", ""))
    except ValueError:
        messages.error(request, _("Choose a day."))
        return _back(item)
    _act(request, lambda: services.place_on(request.user, item, day=day))
    return _back(item, day)


@login_required
@require_POST
def item_replace(request, draft_pk, item_pk):
    """Swap an idea, or a saved place that didn't fit, for something on a day."""
    idea = _item_for(request, draft_pk, item_pk)
    try:
        target = idea.draft.items.get(pk=int(request.POST.get("with", "")))
    except ValueError, PlanItem.DoesNotExist:
        messages.error(request, _("Choose something on a day to swap with."))
        return _back(idea)
    day = target.date
    _act(request, lambda: services.replace(request.user, idea, target))
    return _back(idea, day)


def _time(text):
    try:
        return time.fromisoformat(text)
    except ValueError:
        return None


@login_required
@require_POST
def item_time(request, draft_pk, item_pk):
    item = _item_for(request, draft_pk, item_pk)
    starts_at, ends_at = (
        _time(request.POST.get("starts_at", "")),
        _time(request.POST.get("ends_at", "")),
    )
    if starts_at is None or ends_at is None:
        messages.error(request, _("Give a start and an end time."))
    else:
        _act(
            request,
            lambda: services.set_time(request.user, item, starts_at=starts_at, ends_at=ends_at),
        )
    return _back(item, item.date)


@login_required
@require_POST
def draft_confirm(request, draft_pk):
    draft = _draft_for(request.user, draft_pk)
    added = _act(request, lambda: services.confirm(request.user, draft))
    if added is None:
        return _back(draft)
    messages.success(
        request,
        ngettext(
            "Added %(count)s stop to the plan and saved it to your places.",
            "Added %(count)s stops to the plan and saved them to your places.",
            added,
        )
        % {"count": added},
    )
    return redirect("trips:detail", pk=draft.trip_id)


@login_required
@require_POST
def draft_discard(request, draft_pk):
    draft = _draft_for(request.user, draft_pk)
    trip_id = draft.trip_id
    services.discard(request.user, draft)
    messages.success(request, _("Suggestions discarded. Your plan wasn't changed."))
    return redirect("trips:detail", pk=trip_id)
