"""Changing a suggested plan, and confirming it into the trip.

Nothing here touches the trip's plan or the person's places until `confirm`: until then the draft
is only suggestions, which can be moved, swapped, re-timed or dropped freely.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.places import services as place_services
from apps.places import wiki
from apps.trips import itinerary
from apps.trips.services import TripError, _require_editor

from . import builder
from .models import PlanDraft, PlanItem


class PlanError(Exception):
    pass


def _check_open(actor, draft):
    _require_editor(actor, draft.trip)
    if draft.status != PlanDraft.Status.DRAFT:
        raise PlanError(_("This plan was already added to the trip."))


def _days(draft):
    day, days = draft.stop.starts_on, []
    while day <= draft.stop.ends_on:
        days.append(day)
        day += timedelta(days=1)
    return days


def _last_position(draft, day):
    last = draft.items.filter(date=day).order_by("-position").first()
    return last.position + 1 if last else 0


@transaction.atomic
def remove(actor, item):
    """Take a suggestion off its day; it goes back among the other ideas."""
    _check_open(actor, item.draft)
    day = item.date
    item.date = item.starts_at = item.ends_at = None
    item.time_fixed = False
    item.save(update_fields=["date", "starts_at", "ends_at", "time_fixed"])
    if day:
        builder.retime(item.draft, day)


def _slot_for_day(draft, day, item):
    if item.slot in (PlanItem.Slot.SIGHT, PlanItem.Slot.DRINK):
        return item.slot
    has = set(draft.items.filter(date=day).values_list("slot", flat=True))
    return PlanItem.Slot.LUNCH if PlanItem.Slot.LUNCH not in has else PlanItem.Slot.DINNER


@transaction.atomic
def place_on(actor, item, *, day):
    """Put an idea on a day, or move a suggestion to another day."""
    draft = item.draft
    _check_open(actor, draft)
    if day not in _days(draft):
        raise PlanError(_("That day isn't part of this city's stay."))
    before = item.date
    item.slot = _slot_for_day(draft, day, item)
    item.date = day
    item.position = _last_position(draft, day)
    item.time_fixed = False
    item.save(update_fields=["slot", "date", "position", "time_fixed"])
    builder.retime(draft, day)
    if before and before != day:
        builder.retime(draft, before)


def _alternative(item):
    """The best unused idea of the same kind, close to the one it replaces."""
    kinds = (
        [PlanItem.Slot.SIGHT]
        if item.slot == PlanItem.Slot.SIGHT
        else [PlanItem.Slot.LUNCH, PlanItem.Slot.DINNER, PlanItem.Slot.DRINK]
    )
    if item.slot == PlanItem.Slot.DRINK:
        kinds = [PlanItem.Slot.DRINK]
    ideas = item.draft.items.filter(date__isnull=True, slot__in=kinds)
    return max(
        ideas,
        key=lambda idea: idea.score - 1.5 * builder._km(idea, item),
        default=None,
    )


@transaction.atomic
def swap(actor, item):
    """Replace a suggestion with another idea of the same kind nearby."""
    draft = item.draft
    _check_open(actor, draft)
    other = _alternative(item)
    if other is None or item.date is None:
        raise PlanError(_("There are no more ideas like this one."))
    other.date, other.slot, other.position = item.date, item.slot, item.position
    other.save(update_fields=["date", "slot", "position"])
    day = item.date
    item.date = item.starts_at = item.ends_at = None
    item.time_fixed = False
    # Swapped out, it goes to the end of the ideas, so swapping again shows something new.
    item.score -= 100
    item.save(update_fields=["date", "starts_at", "ends_at", "time_fixed", "score"])
    builder.retime(draft, day)
    return other


@transaction.atomic
def replace(actor, idea, target):
    """Put an idea in the place of something on a day, at its turn; that one goes back among the
    ideas, so it shows as left out and can be swapped back."""
    draft = idea.draft
    _check_open(actor, draft)
    if target.draft_id != draft.pk or target.date is None or idea.date is not None:
        raise PlanError(_("Choose something on a day to swap with."))
    day = target.date
    if idea.slot != PlanItem.Slot.SIGHT and target.slot != PlanItem.Slot.SIGHT:
        idea.slot = target.slot
    idea.date, idea.position, idea.time_fixed = day, target.position, False
    idea.save(update_fields=["slot", "date", "position", "time_fixed"])
    target.date = target.starts_at = target.ends_at = None
    target.time_fixed = False
    target.save(update_fields=["date", "starts_at", "ends_at", "time_fixed"])
    builder.retime(draft, day)
    return target


@transaction.atomic
def set_time(actor, item, *, starts_at, ends_at):
    _check_open(actor, item.draft)
    if item.date is None:
        raise PlanError(_("Put it on a day first."))
    if ends_at <= starts_at:
        raise PlanError(_("It has to end after it starts."))
    item.starts_at, item.ends_at, item.time_fixed = starts_at, ends_at, True
    item.save(update_fields=["starts_at", "ends_at", "time_fixed"])
    builder.retime(item.draft, item.date)


@transaction.atomic
def discard(actor, draft):
    _require_editor(actor, draft.trip)
    draft.delete()


def _note(item):
    return "\n".join(part for part in (item.why, item.details) if part)


@transaction.atomic
def confirm(actor, draft):
    """Save every suggestion still on a day to the person's places, and add it to the trip's plan
    at its time. Returns how many stops were added."""
    _check_open(actor, draft)
    items = list(draft.items.filter(date__isnull=False).select_related("saved_place"))
    if not items:
        raise PlanError(_("There's nothing on the days to add."))
    city = draft.stop.city
    added = []
    for item in items:
        saved = item.saved_place
        if saved is None or saved.user_id != actor.pk:
            saved = place_services.save_suggested(
                actor,
                name=item.name,
                category=item.category,
                lat=item.lat,
                lon=item.lon,
                address=item.address,
                locality=city.display_name,
                country=city.country,
                website=item.url,
                wikidata=item.wikidata,
                note=_note(item),
            )
        try:
            itinerary.add_item(
                actor,
                draft.trip,
                date=item.date,
                starts_at=item.starts_at,
                ends_at=item.ends_at,
                saved_place=saved,
                note=item.why,
            )
        except TripError as error:
            raise PlanError(str(error)) from error
        added.append(saved.place)
    # Greek and English names for the new places, where Wikidata has them.
    wiki.fill_names(added)
    draft.status = PlanDraft.Status.CONFIRMED
    draft.confirmed_at = timezone.now()
    draft.save(update_fields=["status", "confirmed_at"])
    return len(added)
