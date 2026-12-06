"""Every change to a trip goes through here: permission, version check, and change history in one
transaction."""

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import record, snapshot

from .models import City, Trip, TripCity, TripMember

TRIP_FIELDS = ["name"]
STOP_FIELDS = ["city", "starts_on", "ends_on"]


class TripError(Exception):
    pass


class StaleEdit(TripError):
    """Someone else changed the record after this edit started."""


def _check_dates(starts_on, ends_on):
    if ends_on < starts_on:
        raise TripError(_("The end date can't be before the start date."))


def _membership(actor, trip):
    membership = trip.members.filter(user=actor, left_at__isnull=True).first()
    if membership is None:
        raise TripError(_("You're not part of this trip."))
    return membership


def _require_editor(actor, trip):
    if not _membership(actor, trip).can_edit:
        raise TripError(_("You can view this trip but not change it."))


def _require_owner(actor, trip):
    if not _membership(actor, trip).is_owner:
        raise TripError(_("Only the trip's owner can do this."))


def _locked(model, pk, version):
    """Lock the row and confirm nobody changed it since the edit started."""
    instance = model.objects.select_for_update().get(pk=pk)
    if instance.version != version:
        raise StaleEdit(_("Someone changed this in the meantime. Please check it and try again."))
    return instance


def find_or_create_city(*, name, country, language):
    """Reuse a city the app already knows by either of its names, or add it in this language."""
    name, country = name.strip(), country.strip()
    for field in ("name_el", "name_en"):
        city = City.objects.filter(**{f"{field}__iexact": name, "country__iexact": country}).first()
        if city is not None:
            return city
    field = "name_el" if language == "el" else "name_en"
    return City.objects.create(**{field: name, "country": country})


@transaction.atomic
def create_trip(user, *, name, city_name, country, starts_on, ends_on, language):
    _check_dates(starts_on, ends_on)
    trip = Trip.objects.create(name=name.strip(), created_by=user)
    TripMember.objects.create(trip=trip, user=user, role=TripMember.Role.OWNER)
    city = find_or_create_city(name=city_name, country=country, language=language)
    stop = TripCity.objects.create(trip=trip, city=city, starts_on=starts_on, ends_on=ends_on)
    record(
        actor=user,
        entity=trip,
        trip_id=trip.pk,
        action=ChangeLog.Action.CREATE,
        after=snapshot(trip, TRIP_FIELDS),
    )
    record(
        actor=user,
        entity=stop,
        trip_id=trip.pk,
        action=ChangeLog.Action.CREATE,
        after=snapshot(stop, STOP_FIELDS),
    )
    return trip


@transaction.atomic
def rename_trip(actor, trip, *, version, name):
    _require_editor(actor, trip)
    trip = _locked(Trip, trip.pk, version)
    before = snapshot(trip, TRIP_FIELDS)
    trip.name = name.strip()
    trip.version += 1
    trip.save(update_fields=["name", "version", "updated_at"])
    record(
        actor=actor,
        entity=trip,
        trip_id=trip.pk,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after=snapshot(trip, TRIP_FIELDS),
    )
    return trip


@transaction.atomic
def delete_trip(actor, trip, *, version):
    """Kept in the database but hidden everywhere, so a mistake can be undone by an admin."""
    _require_owner(actor, trip)
    trip = _locked(Trip, trip.pk, version)
    trip.deleted_at = timezone.now()
    trip.version += 1
    trip.save(update_fields=["deleted_at", "version", "updated_at"])
    record(
        actor=actor,
        entity=trip,
        trip_id=trip.pk,
        action=ChangeLog.Action.DELETE,
        before=snapshot(trip, TRIP_FIELDS),
    )


@transaction.atomic
def add_stop(actor, trip, *, city_name, country, starts_on, ends_on, language):
    _require_editor(actor, trip)
    _check_dates(starts_on, ends_on)
    city = find_or_create_city(name=city_name, country=country, language=language)
    stop = TripCity.objects.create(trip=trip, city=city, starts_on=starts_on, ends_on=ends_on)
    record(
        actor=actor,
        entity=stop,
        trip_id=trip.pk,
        action=ChangeLog.Action.CREATE,
        after=snapshot(stop, STOP_FIELDS),
    )
    return stop


@transaction.atomic
def update_stop(actor, stop, *, version, city_name, country, starts_on, ends_on, language):
    _require_editor(actor, stop.trip)
    _check_dates(starts_on, ends_on)
    stop = _locked(TripCity, stop.pk, version)
    before = snapshot(stop, STOP_FIELDS)
    stop.city = find_or_create_city(name=city_name, country=country, language=language)
    stop.starts_on, stop.ends_on = starts_on, ends_on
    stop.version += 1
    stop.save(update_fields=["city", "starts_on", "ends_on", "version"])
    record(
        actor=actor,
        entity=stop,
        trip_id=stop.trip_id,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after=snapshot(stop, STOP_FIELDS),
    )
    return stop


@transaction.atomic
def remove_stop(actor, stop, *, version):
    _require_editor(actor, stop.trip)
    # Lock the trip, so two people can't each remove one of the last two cities at once.
    Trip.objects.select_for_update().get(pk=stop.trip_id)
    stop = _locked(TripCity, stop.pk, version)
    if TripCity.objects.filter(trip_id=stop.trip_id).count() == 1:
        raise TripError(_("A trip needs at least one city."))
    record(
        actor=actor,
        entity=stop,
        trip_id=stop.trip_id,
        action=ChangeLog.Action.DELETE,
        before=snapshot(stop, STOP_FIELDS),
    )
    stop.delete()


@transaction.atomic
def mark_offline_map(actor, stop, *, done):
    """Downloading a city in Google Maps is the same for everyone, so any member can tick it."""
    _membership(actor, stop.trip)
    stop.offline_map_at = timezone.now() if done else None
    stop.save(update_fields=["offline_map_at"])
    return stop


@transaction.atomic
def set_morning_summary(actor, trip, *, on):
    """Each person chooses for themself, so this changes only their own membership."""
    membership = _membership(actor, trip)
    membership.morning_summary = on
    membership.save(update_fields=["morning_summary"])
    return membership
