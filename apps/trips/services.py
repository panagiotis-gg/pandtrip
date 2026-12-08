"""Every change to a trip goes through here: permission, version check, and change history in one
transaction."""

import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import record, snapshot

from .models import City, JournalEntry, PackingItem, Trip, TripCity, TripMember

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


# Inviting people. The owner shares a link; anyone with an account who opens it and taps Join
# becomes an editor of the trip, and keeps that until they leave or the owner removes them.

MEMBER_FIELDS = ["user", "role"]


def _new_token():
    return secrets.token_urlsafe(32)


@transaction.atomic
def invite_token(actor, trip):
    """The trip's current invitation link, made the first time the owner asks for it."""
    _require_owner(actor, trip)
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if not trip.invite_token:
        trip.invite_token = _new_token()
        trip.save(update_fields=["invite_token"])
    return trip.invite_token


@transaction.atomic
def renew_invite_token(actor, trip):
    """A new link; the old one stops working, for when it reached the wrong people."""
    _require_owner(actor, trip)
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    trip.invite_token = _new_token()
    trip.save(update_fields=["invite_token"])
    return trip.invite_token


def trip_for_invite(token):
    """The trip a link leads to, or None when the link is wrong, replaced, or the trip deleted."""
    if not token:
        return None
    return Trip.objects.filter(invite_token=token, deleted_at__isnull=True).first()


@transaction.atomic
def join_trip(user, token):
    """Returns the trip and whether the person just joined (False when already part of it)."""
    trip = trip_for_invite(token)
    if trip is None:
        raise TripError(_("This invitation link doesn't work any more. Ask for a new one."))
    if trip.members.filter(user=user, left_at__isnull=True).exists():
        return trip, False
    try:
        with transaction.atomic():
            member = TripMember.objects.create(trip=trip, user=user, role=TripMember.Role.EDITOR)
    except IntegrityError:
        # The same person tapped Join twice at once.
        return trip, False
    record(
        actor=user,
        entity=member,
        trip_id=trip.pk,
        action=ChangeLog.Action.CREATE,
        after=snapshot(member, MEMBER_FIELDS),
    )
    return trip, True


def _end_membership(actor, member):
    member.left_at = timezone.now()
    member.morning_summary = False
    member.save(update_fields=["left_at", "morning_summary"])
    record(
        actor=actor,
        entity=member,
        trip_id=member.trip_id,
        action=ChangeLog.Action.DELETE,
        before=snapshot(member, MEMBER_FIELDS),
    )


@transaction.atomic
def remove_member(actor, trip, member_pk):
    _require_owner(actor, trip)
    member = trip.members.filter(pk=member_pk, left_at__isnull=True).first()
    if member is None:
        raise TripError(_("That person isn't part of this trip any more."))
    if member.is_owner:
        raise TripError(_("The trip's owner can't be removed."))
    _end_membership(actor, member)
    return member


@transaction.atomic
def leave_trip(actor, trip):
    member = _membership(actor, trip)
    if member.is_owner:
        raise TripError(_("The owner can't leave the trip. Delete it instead."))
    _end_membership(actor, member)


def set_share_places(actor, trip, *, on):
    """Each person chooses for themself, so this changes only their own membership."""
    membership = _membership(actor, trip)
    membership.share_places = on
    membership.save(update_fields=["share_places"])
    return membership


STAY_FIELDS = ["stay_name", "stay_lat", "stay_lon"]


@transaction.atomic
def share_city(actor, stop, *, notes):
    """A read-only link to the city's plan, made once and kept; asking again only changes whether
    the person's notes go with it."""
    _require_editor(actor, stop.trip)
    stop = TripCity.objects.select_for_update().get(pk=stop.pk)
    if not stop.share_token:
        stop.share_token = _new_token()
    stop.shared_by = actor
    stop.share_notes = notes
    stop.save(update_fields=["share_token", "shared_by", "share_notes"])
    return stop


@transaction.atomic
def stop_sharing_city(actor, stop):
    """The link stops working at once. Sharing again makes a new one."""
    _require_editor(actor, stop.trip)
    TripCity.objects.filter(pk=stop.pk).update(share_token=None, shared_by=None, share_notes=False)


def shared_city(token):
    """The city a share link points to, or None once sharing was turned off or the trip deleted."""
    if not token:
        return None
    return (
        TripCity.objects.select_related("city", "trip", "shared_by")
        .filter(share_token=token, trip__deleted_at__isnull=True)
        .first()
    )


@transaction.atomic
def set_stay(actor, stop, *, name, lat, lon):
    """Where the group sleeps in this city. Any editor can set it; it's the same for everyone."""
    _require_editor(actor, stop.trip)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise TripError(_("That position isn't on the map."))
    stop = TripCity.objects.select_for_update().get(pk=stop.pk)
    before = snapshot(stop, STAY_FIELDS)
    stop.stay_name = name.strip()[:200]
    stop.stay_lat, stop.stay_lon = lat, lon
    stop.save(update_fields=STAY_FIELDS)
    record(
        actor=actor,
        entity=stop,
        trip_id=stop.trip_id,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after=snapshot(stop, STAY_FIELDS),
    )
    return stop


@transaction.atomic
def clear_stay(actor, stop):
    _require_editor(actor, stop.trip)
    stop = TripCity.objects.select_for_update().get(pk=stop.pk)
    before = snapshot(stop, STAY_FIELDS)
    stop.stay_name, stop.stay_lat, stop.stay_lon = "", None, None
    stop.save(update_fields=STAY_FIELDS)
    record(
        actor=actor,
        entity=stop,
        trip_id=stop.trip_id,
        action=ChangeLog.Action.UPDATE,
        before=before,
        after=snapshot(stop, STAY_FIELDS),
    )
    return stop


@transaction.atomic
def calendar_link(actor, trip, *, on):
    """This person's private calendar link for the trip: made when they turn it on, gone when they
    turn it off, so a link that reached someone else can be stopped."""
    membership = TripMember.objects.select_for_update().get(pk=_membership(actor, trip).pk)
    membership.calendar_token = (membership.calendar_token or _new_token()) if on else None
    membership.save(update_fields=["calendar_token"])
    return membership


def calendar_member(token):
    """Whose calendar link this is, while they're still on a trip that still exists."""
    if not token:
        return None
    return (
        TripMember.objects.filter(
            calendar_token=token, left_at__isnull=True, trip__deleted_at__isnull=True
        )
        .select_related("trip", "user")
        .first()
    )


@transaction.atomic
def share_story(actor, trip, *, on):
    """A read-only link to the trip's story. Off empties it; on again makes a new one."""
    _require_editor(actor, trip)
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    trip.story_token = (trip.story_token or _new_token()) if on else None
    trip.save(update_fields=["story_token"])
    return trip


def shared_story(token):
    if not token:
        return None
    return Trip.objects.filter(story_token=token, deleted_at__isnull=True).first()


# Packing: one shared list per trip. Anyone on the trip who can edit it adds and ticks things.
PACKING_LIMIT = 300


def add_packing(actor, trip, texts):
    """Add things to take, skipping ones already on the list. Returns how many were added."""
    _require_editor(actor, trip)
    have = {text.casefold() for text in trip.packing.values_list("text", flat=True)}
    room = PACKING_LIMIT - len(have)
    added = []
    for text in texts:
        text = " ".join(text.split())[:100]
        if text and text.casefold() not in have and len(added) < room:
            have.add(text.casefold())
            added.append(PackingItem(trip=trip, text=text, added_by=actor))
    PackingItem.objects.bulk_create(added)
    return len(added)


def add_packing_item(actor, trip, text, *, client_id):
    """One thing added on a phone, maybe offline. Sending it again returns the same one."""
    _require_editor(actor, trip)
    existing = PackingItem.objects.filter(client_id=client_id).first()
    if existing is not None:
        if existing.trip_id != trip.pk:
            raise TripError(_("This change couldn't be read."))
        return existing
    text = " ".join(text.split())[:100]
    if not text:
        raise TripError(_("Write what to take."))
    if trip.packing.count() >= PACKING_LIMIT:
        raise TripError(_("The list is full."))
    return PackingItem.objects.create(trip=trip, text=text, added_by=actor, client_id=client_id)


def set_packed(actor, item, *, packed):
    _require_editor(actor, item.trip)
    PackingItem.objects.filter(pk=item.pk).update(packed=packed)


def remove_packing(actor, item):
    _require_editor(actor, item.trip)
    item.delete()


def clear_packed(actor, trip):
    """Untick everything, for the way back."""
    _require_editor(actor, trip)
    trip.packing.update(packed=False)


@transaction.atomic
def save_journal(actor, trip, day, text):
    """The day's journal entry; empty text removes it."""
    _require_editor(actor, trip)
    text = text.strip()[: JournalEntry._meta.get_field("text").max_length]
    if not text:
        JournalEntry.objects.filter(trip=trip, date=day).delete()
        return None
    entry, _created = JournalEntry.objects.update_or_create(
        trip=trip, date=day, defaults={"text": text, "updated_by": actor}
    )
    return entry
