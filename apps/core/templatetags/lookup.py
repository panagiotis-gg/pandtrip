from django import template
from django.urls import reverse
from django.utils import formats
from django.utils.http import urlencode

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


@register.simple_tag
def place_url(saved, user, trip, back=""):
    """Where a saved place's details open: the person's own place page, or, for a place someone
    else on the trip saved, its page within the trip. back: the page to return to."""
    if saved is None:
        return ""
    if saved.user_id == user.pk:
        url = reverse("places:detail", args=[saved.pk])
    else:
        url = reverse("trips:shared_place", args=[trip.pk, saved.pk])
    return f"{url}?{urlencode({'back': back})}" if back else url


@register.simple_tag
def back_from(request):
    """The page a place was opened from, when it's one of this site's own pages; else ""."""
    back = request.GET.get("back", "")
    if back.startswith("/") and not back.startswith("//") and "\\" not in back:
        return back
    return ""
