from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class ImportBatch(models.Model):
    """One uploaded export. Its rows are matched a few at a time, then reviewed."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="import_batches"
    )
    file_name = models.CharField(max_length=255)
    file_hash = models.CharField(max_length=64)
    # Where to look for places whose rows have no coordinates, as most list rows don't.
    city_hint = models.CharField(_("city"), max_length=100, blank=True)
    # Where each list's places are, by list name, for rows with no pin. Lists often hold one city
    # each ("Activities in London"), so this finds far more than one city for the whole file.
    list_cities = models.JSONField(default=dict, blank=True)
    # Matching waits until the person has seen the lists and their cities. Imports from before
    # this step existed count as ready.
    lists_ready = models.BooleanField(default=True)
    language = models.CharField(max_length=8)
    unreadable = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "file_hash"])]

    def __str__(self):
        return self.file_name

    def city_for(self, list_name):
        return (self.list_cities or {}).get(list_name) or self.city_hint


class ImportRow(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", _("Waiting")
        ADDED = "added", _("Added")
        REVIEW = "review", _("Needs a look")
        SKIPPED = "skipped", _("Skipped")
        DUPLICATE = "duplicate", _("Already on your list")

    class Match(models.TextChoices):
        CONFIRMED = "confirmed", _("Matched")
        UNCERTAIN = "uncertain", _("Unsure")
        UNMATCHED = "unmatched", _("Not on the map")

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="rows")
    position = models.PositiveIntegerField()
    list_name = models.CharField(max_length=200)
    name = models.CharField(max_length=200, blank=True)
    note = models.TextField(blank=True)
    google_url = models.URLField(max_length=1000, blank=True)
    address = models.CharField(max_length=300, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    import_key = models.CharField(max_length=40)
    state = models.CharField(max_length=10, choices=State, default=State.PENDING)
    match = models.CharField(max_length=10, choices=Match, blank=True)
    # Possible map matches for an unsure row, as read from the search, for the person to choose.
    candidates = models.JSONField(default=list, blank=True)
    saved_place = models.ForeignKey(
        "places.SavedPlace", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["batch", "position"], name="one_row_per_position"),
        ]

    def __str__(self):
        return self.name or self.google_url
