"""Positions from Google Maps links, including the short ones the Share button gives on a phone.

A short link (maps.app.goo.gl/…) holds no coordinates; it redirects to a long link that does. Only
the short-link host is ever contacted, and only the address it redirects to is read: Google's own
pages are never fetched. Each hop must again be a Google Maps address, so a link can't be used to
make the server reach anywhere else.
"""

import logging
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings

from apps.imports.takeout import coordinates_from_url

logger = logging.getLogger(__name__)

TIMEOUT = 6
MAX_HOPS = 4
SHORT_HOSTS = {"maps.app.goo.gl", "goo.gl"}
LINK = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class Unavailable(Exception):
    """The short link couldn't be followed: no connection, or Google didn't answer."""


def find_link(text):
    """The first web address in a piece of text, such as "Acropolis https://maps.app.goo.gl/x"."""
    match = LINK.search(text or "")
    return match.group(0).rstrip(".,;)") if match else ""


def is_short(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in SHORT_HOSTS:
        return False
    return host != "goo.gl" or parsed.path.startswith("/maps")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _next_hop(url):
    request = urllib.request.Request(  # noqa: S310 (only a checked short-link host)
        url, method="GET", headers={"User-Agent": settings.NOMINATIM_USER_AGENT}
    )
    try:
        response = _opener.open(request, timeout=TIMEOUT)  # noqa: S310 (checked short-link host)
        response.close()
        return ""
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            return error.headers.get("Location", "")
        raise Unavailable(f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise Unavailable(str(error)) from error


def expand(url):
    """The long Google Maps link a short one stands for, or the link itself when it isn't short."""
    for _hop in range(MAX_HOPS):
        if not is_short(url):
            return url
        location = _next_hop(url)
        if not location:
            return url
        if not location.startswith(("http://", "https://")):
            return url
        url = location
    return url


def position(text):
    """(lat, lon) from coordinates or a Google Maps link in the text, or None when it has neither.
    Raises Unavailable when a short link couldn't be followed."""
    link = find_link(text)
    if not link:
        return None
    if is_short(link):
        try:
            link = expand(link)
        except Unavailable:
            logger.warning("Couldn't follow a Google Maps short link")
            raise
    return coordinates_from_url(link)
