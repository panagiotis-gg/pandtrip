from django import template
from django.utils import formats

register = template.Library()


@register.filter
def get_item(mapping, key):
    """mapping[key] in a template, or nothing when it's missing."""
    return mapping.get(key, ()) if mapping else ()


@register.filter
def distance(metres):
    """850 m, or 1.4 km, written the local way."""
    if metres is None:
        return ""
    if metres < 1000:
        return f"{round(metres, -1):.0f} m"
    return f"{formats.number_format(metres / 1000, 1)} km"


CATEGORY_ICONS = {
    "eat": "🍽️",
    "see": "🏛️",
    "museum": "🖼️",
    "nature": "🌳",
    "shop": "🛍️",
}


@register.filter
def category_icon(category):
    """A picture for places without a photo, by what kind of place they are."""
    return CATEGORY_ICONS.get(category, "📍")
