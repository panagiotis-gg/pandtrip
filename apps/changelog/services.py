from django.forms.models import model_to_dict

from .models import ChangeLog


def snapshot(instance, fields):
    """The fields worth keeping, as plain values that fit in JSON."""
    return model_to_dict(instance, fields=fields)


def record(*, actor, entity, action, trip_id=None, before=None, after=None):
    return ChangeLog.objects.create(
        actor=actor,
        entity_type=entity._meta.label_lower,
        entity_id=entity.pk,
        trip_id=trip_id,
        action=action,
        before=before,
        after=after,
    )
