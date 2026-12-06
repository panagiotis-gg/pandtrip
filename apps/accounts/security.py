from django.conf import settings

from .models import normalize_email


def login_identifier(request, credentials):
    """Key lockouts on the normalized email, so changing its case cannot dodge them."""
    username = (credentials or {}).get("username") or request.POST.get("username")
    return normalize_email(username)


def client_ip(request):
    """The visitor's real address. Behind our proxy, it's the entry the proxy itself added last."""
    if settings.TRUST_REVERSE_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.rsplit(",", 1)[-1].strip()
    return request.META.get("REMOTE_ADDR", "")
