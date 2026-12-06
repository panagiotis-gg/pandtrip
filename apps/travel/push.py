"""Morning summaries: one notification each day of a trip, for people who switched it on.

They're built from the day's plan, so they need no location: "3 stops, the first at 10:00. Saved
places near today's stops you haven't planned: ...". Free hosting sleeps, so a scheduled GitHub
Actions job runs `manage.py send_morning_summaries` instead of the web server.
"""

import json
import logging

from django.conf import settings
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from pywebpush import WebPushException, webpush

from apps.places.models import SavedPlace
from apps.trips import itinerary
from apps.trips.models import ItineraryItem, TripMember

from .models import PushSubscription

logger = logging.getLogger(__name__)

NAMES_SHOWN = 3


def summary_for(member, day):
    """The notification for one person on one trip, or None when the trip isn't on that day."""
    trip = member.trip
    days = itinerary.trip_days(trip)
    if day not in days:
        return None
    with translation.override(member.user.locale):
        items = list(
            trip.items.filter(date=day, status=ItineraryItem.Status.PLANNED).select_related("place")
        )
        cities = " → ".join(city.display_name for city in days[day])
        title = _("Today in %(cities)s") % {"cities": cities}
        if items:
            first = items[0]
            lines = [
                ngettext(
                    "%(count)s stop, at %(time)s: %(name)s.",
                    "%(count)s stops, the first at %(time)s: %(name)s.",
                    len(items),
                )
                % {
                    "count": len(items),
                    "time": first.starts_at.strftime("%H:%M"),
                    "name": first.display_name,
                }
            ]
        else:
            lines = [_("Nothing planned yet.")]
        saved = SavedPlace.objects.filter(user=member.user).select_related("place")
        near = itinerary.suggestions(saved, items, days[day])
        if near:
            names = ", ".join(s.saved.place.display_name for s in near[:NAMES_SHOWN])
            heading = (
                _("Saved places near today's stops: %(names)s")
                if items
                else _("Saved places in this city: %(names)s")
            )
            lines.append(heading % {"names": names})
        return {"title": title, "body": " ".join(lines), "url": "/today/"}


def send(user, payload):
    """Send to every phone the person subscribed. Returns how many got it."""
    delivered = 0
    for subscription in PushSubscription.objects.filter(user=user):
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=json.dumps(payload),
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": settings.VAPID_SUBJECT},
                ttl=6 * 3600,
            )
        except WebPushException as error:
            status = getattr(error.response, "status_code", None)
            if status in (404, 410):
                # The phone unsubscribed or the app was removed: stop trying.
                subscription.delete()
            else:
                logger.warning("A push wasn't delivered: %s", status)
            continue
        delivered += 1
    return delivered


def send_all(day=None):
    """Every switched-on summary for today. Returns (people, delivered)."""
    day = day or timezone.localdate()
    people = delivered = 0
    members = TripMember.objects.filter(
        morning_summary=True, left_at__isnull=True, trip__deleted_at__isnull=True
    ).select_related("trip", "user")
    for member in members:
        payload = summary_for(member, day)
        if payload is None:
            continue
        people += 1
        delivered += send(member.user, payload)
    return people, delivered
