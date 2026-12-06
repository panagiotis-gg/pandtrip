from urllib.parse import urlencode

from django.conf import settings
from django.db import models
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _

from .routing import Mode


class City(models.Model):
    """A city as people type it. M2 links cities to OpenStreetMap, with coordinates."""

    name_el = models.CharField(_("name in Greek"), max_length=100, blank=True)
    name_en = models.CharField(_("name in English"), max_length=100, blank=True)
    country = models.CharField(_("country"), max_length=100, blank=True)

    class Meta:
        verbose_name_plural = "cities"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(name_el="") | ~models.Q(name_en=""),
                name="city_has_a_name",
            ),
        ]

    def __str__(self):
        return self.display_name

    @property
    def google_maps_url(self):
        query = ", ".join(filter(None, (self.name_en or self.name_el, self.country)))
        return "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query})

    @property
    def display_name(self):
        """The name in the current language, or the other one when it's missing."""
        if translation.get_language() == "el":
            return self.name_el or self.name_en
        return self.name_en or self.name_el


class Trip(models.Model):
    name = models.CharField(_("trip name"), max_length=100)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Every edit says which version it started from, so a stale page or a phone that was offline
    # can't overwrite a newer change without noticing.
    version = models.PositiveIntegerField(default=1)
    deleted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.name


class TripCity(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="stops")
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name="+")
    starts_on = models.DateField(_("from"))
    ends_on = models.DateField(_("until"))
    # When the person said they'd downloaded this city in Google Maps, for offline directions.
    offline_map_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["starts_on", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_on__gte=models.F("starts_on")),
                name="trip_city_ends_after_it_starts",
            ),
        ]

    def __str__(self):
        return f"{self.city} in {self.trip}"


class TripMember(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", _("Owner")
        EDITOR = "editor", _("Editor")
        VIEWER = "viewer", _("Viewer")

    EDITOR_ROLES = (Role.OWNER, Role.EDITOR)

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="trip_memberships"
    )
    role = models.CharField(max_length=10, choices=Role, default=Role.VIEWER)
    joined_at = models.DateTimeField(default=timezone.now)
    # Opt-in, per person and trip: a notification each morning of the trip with the day's plan
    # and the saved places near it.
    morning_summary = models.BooleanField(default=False)
    # Leaving keeps the row, so the change history still says who made each change.
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["joined_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "user"],
                condition=models.Q(left_at__isnull=True),
                name="one_active_membership_per_trip",
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=["owner", "editor", "viewer"]),
                name="trip_member_role_valid",
            ),
        ]

    def __str__(self):
        return f"{self.user} in {self.trip}"

    @property
    def can_edit(self):
        return self.role in self.EDITOR_ROLES

    @property
    def is_owner(self):
        return self.role == self.Role.OWNER


class ItineraryItem(models.Model):
    """One planned stop on one day: a saved place, or something without a place, like lunch."""

    class Status(models.TextChoices):
        PLANNED = "planned", _("Planned")
        DONE = "done", _("Done")
        SKIPPED = "skipped", _("Skipped")

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="items")
    date = models.DateField(_("day"))
    starts_at = models.TimeField(_("from"))
    ends_at = models.TimeField(_("until"))
    # The shared place, so everyone on the trip sees it, and the saved place of whoever added it,
    # whose status follows the plan: scheduled, then visited, or back to want.
    place = models.ForeignKey(
        "places.Place", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    saved_place = models.ForeignKey(
        "places.SavedPlace",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="itinerary_items",
    )
    title = models.CharField(_("title"), max_length=200, blank=True)
    note = models.TextField(_("note"), blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PLANNED)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # How to get here from the previous stop. The time and distance are worked out from the
    # places and kept, so they're still there offline; they're redone when either end changes.
    travel_mode = models.CharField(
        _("getting there"), max_length=10, choices=Mode, default=Mode.WALK
    )
    leg_from = models.ForeignKey(
        "places.Place", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    leg_mode = models.CharField(max_length=10, blank=True)
    leg_minutes = models.PositiveIntegerField(null=True, blank=True)
    leg_metres = models.PositiveIntegerField(null=True, blank=True)
    leg_source = models.CharField(max_length=10, blank=True)
    # Chosen by the phone for edits made offline (M6), so a retried send can't add a stop twice.
    client_id = models.UUIDField(null=True, blank=True, unique=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["date", "starts_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(place__isnull=True, title=""),
                name="item_has_a_place_or_a_title",
            ),
        ]
        indexes = [models.Index(fields=["trip", "date"])]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return self.title or (self.place.display_name if self.place else "")
