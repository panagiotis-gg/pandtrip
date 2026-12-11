from urllib.parse import urlencode

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.utils import translation
from django.utils.translation import gettext_lazy as _

from apps.core.text import search_key


def localized_name(name, name_el, name_en):
    """The name in the current language. In Greek, English comes before the local name, which can be
    in a language the reader doesn't know; in English, the local name is the fallback."""
    if translation.get_language() == "el":
        return name_el or name_en or name
    return name_en or name


class Category(models.TextChoices):
    EAT = "eat", _("Eat and drink")
    SEE = "see", _("Sights")
    MUSEUM = "museum", _("Museums")
    NATURE = "nature", _("Parks and nature")
    SHOP = "shop", _("Shopping")
    OTHER = "other", _("Other")


class Place(models.Model):
    """A real place, shared by everyone who saves it. What a person thinks of it is a SavedPlace."""

    class Source(models.TextChoices):
        OSM = "osm", "OpenStreetMap"
        OWN = "own", _("Added by hand")
        GOOGLE = "google", _("Imported from Google Maps")
        WIKIPEDIA = "wiki", "Wikipedia"
        WIKIVOYAGE = "voyage", "Wikivoyage"

    name = models.CharField(_("name"), max_length=200)
    name_el = models.CharField(max_length=200, blank=True)
    name_en = models.CharField(max_length=200, blank=True)
    category = models.CharField(_("category"), max_length=10, choices=Category)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    address = models.CharField(_("address"), max_length=300, blank=True)
    locality = models.CharField(_("city"), max_length=100, blank=True)
    country = models.CharField(_("country"), max_length=100, blank=True)
    # OpenStreetMap's opening hours, kept as written there. M4 reads them for conflict warnings.
    opening_hours = models.CharField(max_length=500, blank=True)
    website = models.URLField(max_length=500, blank=True)
    # The link from someone's Google Maps list, which opens that exact place in Google Maps.
    google_maps_url = models.URLField(max_length=1000, blank=True)
    source = models.CharField(max_length=10, choices=Source)
    # From Wikidata and Wikipedia, when the map links the place to them: a photo with its credit
    # page, and a short description per language ({"el": {"text", "url", "title"}, "en": ...}).
    wikidata = models.CharField(max_length=20, blank=True)
    wikipedia = models.CharField(max_length=300, blank=True)
    image_url = models.URLField(max_length=1000, blank=True)
    image_credit_url = models.URLField(max_length=1000, blank=True)
    descriptions = models.JSONField(default=dict, blank=True)
    # When those were last looked up, so a place without any isn't asked about every time.
    info_checked_at = models.DateTimeField(null=True, blank=True)
    # Google's id for the same place, which Google's terms allow keeping; its ratings may not be
    # kept, so they're asked for each time they're shown.
    google_place_id = models.CharField(max_length=300, blank=True)
    osm_type = models.CharField(max_length=10, blank=True)
    osm_id = models.BigIntegerField(null=True, blank=True)
    refreshed_at = models.DateTimeField(null=True, blank=True)
    # Every name and the city in one plain form, so search ignores accents and alphabet.
    search_key = models.TextField(editable=False, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["osm_type", "osm_id"],
                condition=models.Q(osm_id__isnull=False),
                name="one_place_per_osm_object",
            ),
            models.CheckConstraint(
                condition=models.Q(lat__isnull=True, lon__isnull=True)
                | models.Q(lat__range=(-90, 90), lon__range=(-180, 180)),
                name="place_coordinates_valid",
            ),
        ]

    def __str__(self):
        return self.display_name

    def save(self, *args, **kwargs):
        self.search_key = search_key(
            self.name, self.name_el, self.name_en, self.locality, self.address
        )
        super().save(*args, **kwargs)

    @property
    def display_name(self):
        return localized_name(self.name, self.name_el, self.name_en)

    def description(self, language=None):
        """The description in the given language, or the other one, as (text, url, language)."""
        language = language or translation.get_language() or "en"
        for lang in (language, "en" if language == "el" else "el"):
            entry = (self.descriptions or {}).get(lang)
            if entry and entry.get("text"):
                return entry["text"], entry.get("url", ""), lang
        return "", "", ""

    @property
    def has_location(self):
        return self.lat is not None and self.lon is not None

    @property
    def open_url(self):
        """The place itself in Google Maps: the saved Google link when there is one."""
        if self.google_maps_url:
            return self.google_maps_url
        return "https://www.google.com/maps/search/?" + urlencode(
            {"api": 1, "query": f"{self.lat},{self.lon}" if self.has_location else self.name}
        )

    @property
    def reviews_url(self):
        """The place's own listing in Google Maps, with its reviews and photos: found by its name
        and where it is, since a bare position only drops a pin."""
        if self.google_maps_url:
            return self.google_maps_url
        where = self.address or self.locality
        query = ", ".join(filter(None, (self.name, where, self.country if not where else "")))
        return "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": query})

    @property
    def directions_url(self):
        """Google Maps directions from wherever the phone is. Opens the app when installed."""
        if self.has_location:
            destination = f"{self.lat},{self.lon}"
        else:
            destination = ", ".join(filter(None, (self.name, self.address, self.locality)))
        return "https://www.google.com/maps/dir/?" + urlencode(
            {"api": 1, "destination": destination}
        )


class SavedPlace(models.Model):
    class Status(models.TextChoices):
        WANT = "want", _("Want to visit")
        SCHEDULED = "scheduled", _("Scheduled")
        VISITED = "visited", _("Visited")
        DISMISSED = "dismissed", _("Not going")

    # Still to come: not yet visited and not given up on. These are what reminders are about.
    OPEN_STATUSES = (Status.WANT, Status.SCHEDULED)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_places"
    )
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="saves")
    status = models.CharField(_("status"), max_length=10, choices=Status, default=Status.WANT)
    must_see = models.BooleanField(_("must see"), default=False)
    # A person's own label overrides the map's, such as a bakery they think of as breakfast.
    category = models.CharField(_("category"), max_length=10, choices=Category)
    note = models.TextField(_("note"), blank=True)
    tags = ArrayField(models.CharField(max_length=50), default=list, blank=True)
    # The tags in the same plain form as place names, so search finds both the same way.
    tags_key = models.TextField(editable=False, default="")
    # Which Google Maps entry this came from, so importing the same export again skips it.
    import_key = models.CharField(max_length=40, blank=True, editable=False)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-must_see", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "place"], name="save_a_place_once"),
            models.UniqueConstraint(
                fields=["user", "import_key"],
                condition=~models.Q(import_key=""),
                name="import_a_google_entry_once",
            ),
        ]

    def __str__(self):
        return f"{self.place} ({self.status})"

    def save(self, *args, **kwargs):
        self.tags_key = search_key(*self.tags)
        if "update_fields" in kwargs and "tags" in kwargs["update_fields"]:
            kwargs["update_fields"] = [*kwargs["update_fields"], "tags_key"]
        super().save(*args, **kwargs)

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES


class GoogleUsage(models.Model):
    """Billable Google requests the app made on a day, to stay inside the free allowance."""

    day = models.DateField(unique=True)
    count = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.day}: {self.count}"
