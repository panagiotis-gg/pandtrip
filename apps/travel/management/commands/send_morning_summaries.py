from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.travel.push import send_all


class Command(BaseCommand):
    help = "Send today's morning summary to everyone who switched it on for a trip under way."

    def handle(self, *args, **options):
        if not settings.PUSH_ENABLED:
            raise CommandError("Set VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT first.")
        people, delivered = send_all()
        self.stdout.write(f"Summaries for {people} people, delivered to {delivered} devices.")
