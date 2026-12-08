from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.places.models import Category


class PlanDraft(models.Model):
    """Suggested days for one city of a trip, kept apart from the trip's plan until confirmed."""

    class Pace(models.TextChoices):
        RELAXED = "relaxed", _("Relaxed")
        NORMAL = "normal", _("Normal")
        PACKED = "packed", _("Packed")

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        CONFIRMED = "confirmed", _("Confirmed")

    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="plan_drafts")
    stop = models.ForeignKey("trips.TripCity", on_delete=models.CASCADE, related_name="plan_drafts")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    pace = models.CharField(max_length=10, choices=Pace, default=Pace.RELAXED)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    # Whether the AI chose, or the simpler rules did (no key set up, or the AI was unavailable).
    by_ai = models.BooleanField(default=False)
    # The Wikivoyage guide the ideas came from, for the credit link.
    source_title = models.CharField(max_length=200, blank=True)
    tips = models.JSONField(default=list, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Plan for {self.stop}"


class PlanItem(models.Model):
    """One suggestion: on a day at a time, or (with no day) among the other ideas to choose from."""

    class Slot(models.TextChoices):
        SIGHT = "sight", _("See or do")
        LUNCH = "lunch", _("Lunch")
        DINNER = "dinner", _("Dinner")
        DRINK = "drink", _("Drinks")

    draft = models.ForeignKey(PlanDraft, on_delete=models.CASCADE, related_name="items")
    date = models.DateField(null=True, blank=True)
    starts_at = models.TimeField(null=True, blank=True)
    ends_at = models.TimeField(null=True, blank=True)
    # Set when the person chose the time, so re-timing the day around changes leaves it alone.
    time_fixed = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0)
    slot = models.CharField(max_length=10, choices=Slot)
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=10, choices=Category)
    lat = models.FloatField()
    lon = models.FloatField()
    address = models.CharField(max_length=300, blank=True)
    district = models.CharField(max_length=100, blank=True)
    why = models.TextField(blank=True)
    details = models.CharField(max_length=500, blank=True)
    url = models.URLField(max_length=500, blank=True)
    wikidata = models.CharField(max_length=20, blank=True)
    score = models.FloatField(default=0)
    # One of the person's own saved places, used as it is when confirmed.
    saved_place = models.ForeignKey(
        "places.SavedPlace", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["date", "position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(lat__range=(-90, 90), lon__range=(-180, 180)),
                name="plan_item_position_valid",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def is_idea(self):
        return self.date is None
