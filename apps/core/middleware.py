CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        # The small style block htmx adds.
        "style-src 'self' 'unsafe-inline'",
        # Bootstrap draws its dropdown arrows with data: images. Place photos come from Wikimedia,
        # map pictures from OpenStreetMap on phones that can't draw the map themselves; the map
        # draws its icons from blob: images.
        "img-src 'self' data: blob: https://upload.wikimedia.org https://thumb.wikimedia.org"
        " https://tile.openstreetmap.org https://tiles.openfreemap.org",
        # The map's data, labels and icons come from OpenFreeMap; the weather from Open-Meteo.
        "connect-src 'self' https://tiles.openfreemap.org https://api.open-meteo.com"
        " https://geocoding-api.open-meteo.com",
        # The map draws in a worker loaded from this site.
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
# Location is allowed for this site only: pins and the near-me list read it when asked.
PERMISSIONS_POLICY = "camera=(), geolocation=(self), microphone=(), payment=(), usb=()"


class SecurityHeadersMiddleware:
    """Limits the damage if something ever slips past template escaping."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        return response
