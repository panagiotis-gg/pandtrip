"""Ready-made packing lists to start from. Adding one skips what's already on the trip's list."""

from django.utils.translation import gettext_lazy as _

TEMPLATES = {
    "essentials": (
        _("The essentials"),
        [
            _("Passport or ID"),
            _("Bank cards and some cash"),
            _("Travel insurance details"),
            _("Phone charger"),
            _("Power bank"),
            _("Travel adapter"),
            _("Medicines"),
            _("Toothbrush and toothpaste"),
            _("Sunglasses"),
            _("Comfortable shoes"),
            _("Headphones"),
            _("Water bottle"),
        ],
    ),
    "city": (
        _("City break"),
        [
            _("Day bag"),
            _("Small umbrella"),
            _("Light jacket"),
            _("Something nice for dinner"),
            _("Tickets and bookings"),
        ],
    ),
    "beach": (
        _("Beach"),
        [
            _("Swimsuit"),
            _("Sunscreen"),
            _("Sun hat"),
            _("Flip-flops"),
            _("Beach towel"),
            _("After-sun"),
        ],
    ),
    "winter": (
        _("Winter"),
        [
            _("Warm coat"),
            _("Gloves"),
            _("Scarf"),
            _("Warm hat"),
            _("Thermal layers"),
            _("Waterproof boots"),
            _("Lip balm"),
        ],
    ),
}


def choices():
    return [(key, name) for key, (name, _items) in TEMPLATES.items()]


def items_of(key):
    return [str(text) for text in TEMPLATES[key][1]]
