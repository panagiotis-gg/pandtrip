from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.places import wiki
from apps.places.models import Place


class Command(BaseCommand):
    help = (
        "Look up photos and Wikipedia descriptions for saved places that haven't been looked up "
        "yet. Places from the map are asked about at most once a second."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=500)

    def handle(self, *args, limit, **options):
        places = (
            Place.objects.filter(info_checked_at__isnull=True, saves__isnull=False)
            .filter(Q(source=Place.Source.OSM) | ~Q(wikidata="") | ~Q(wikipedia=""))
            .distinct()[:limit]
        )
        found = checked = 0
        for place in places:
            checked += 1
            found += wiki.enrich(place)
        self.stdout.write(f"Looked up {checked} places; {found} have a photo or description.")
