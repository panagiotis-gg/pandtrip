from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models


class ChangeLog(models.Model):
    """Who changed what, and when. Kept from the start so shared trips (release 2) can show history
    and resolve edits made offline."""

    class Action(models.TextChoices):
        CREATE = "create"
        UPDATE = "update"
        DELETE = "delete"

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    # No foreign keys to the entity or trip: the history must outlive what it describes.
    entity_type = models.CharField(max_length=50)
    entity_id = models.BigIntegerField()
    trip_id = models.BigIntegerField(null=True, blank=True)
    action = models.CharField(max_length=10, choices=Action)
    before = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    after = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["entity_type", "entity_id"]),
            models.Index(fields=["trip_id", "at"]),
        ]

    def __str__(self):
        return f"{self.action} {self.entity_type} {self.entity_id}"
