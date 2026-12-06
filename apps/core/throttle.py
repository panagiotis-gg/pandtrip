"""A simple per-key limit, kept in the cache: at most `limit` uses per `window_seconds`."""

from django.core.cache import cache


def allow(key, *, limit, window_seconds):
    cache_key = f"throttle:{key}"
    if cache.add(cache_key, 1, window_seconds):
        return True
    try:
        count = cache.incr(cache_key)
    except ValueError:
        # Expired between the two calls: start again.
        cache.set(cache_key, 1, window_seconds)
        return True
    return count <= limit
