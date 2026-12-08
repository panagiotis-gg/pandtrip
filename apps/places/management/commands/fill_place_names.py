from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.places import wiki
from apps.places.models import Place


class Command(BaseCommand):
    help = (
        "Give places linked to Wikidata its Greek and English names where the map had only the "
        "local one. Asks Wikidata about 50 places at a time; runs on every deploy."
    )

    def handle(self, *args, **options):
        places = Place.objects.exclude(wikidata="").filter(Q(name_el="") | Q(name_en=""))
        changed = wiki.fill_names(list(places))
        self.stdout.write(f"Named {changed} places in Greek or English.")
