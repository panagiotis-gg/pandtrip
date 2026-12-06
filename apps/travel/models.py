from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class LocationPin(models.Model):
    """A spot someone saved where they stood, such as their hotel or where they parked."""

    class Kind(models.TextChoices):
        HOTEL = "hotel", _("Hotel")
        CAR = "car", _("Car")
        OTHER = "other", _("Pin")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pins"
    )
    trip = models.ForeignKey(
        "trips.Trip", null=True, blank=True, on_delete=models.SET_NULL, related_name="pins"
    )
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.OTHER)
    label = models.CharField(_("label"), max_length=100, blank=True)
    lat = models.FloatField()
    lon = models.FloatField()
    # How sure the phone was, in metres, so a rough fix can be shown as rough.
    accuracy = models.PositiveIntegerField(null=True, blank=True)
    saved_at = models.DateTimeField()
    # Chosen by the phone, which may save a pin with no connection and send it later.
    client_id = models.UUIDField(unique=True)

    class Meta:
        ordering = ["-saved_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(lat__range=(-90, 90), lon__range=(-180, 180)),
                name="pin_coordinates_valid",
            ),
        ]

    def __str__(self):
        return self.label or self.get_kind_display()


class SyncOp(models.Model):
    """A change sent from a phone, kept with its answer. The connection can drop after the server
    applies a change but before the phone hears back; sending it again then gets the same answer
    instead of applying it twice."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    op_id = models.UUIDField()
    result = models.JSONField()
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "op_id"], name="apply_each_change_once"),
        ]

    def __str__(self):
        return str(self.op_id)
