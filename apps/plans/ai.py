"""A free AI model that picks and explains the day plans, through the OpenAI-style chat API that
Google's Gemini and Groq both offer. Set PLAN_AI_API_KEY to turn it on; PLAN_AI_BASE_URL and
PLAN_AI_MODEL choose the service. Without a key, plans are put together by simpler rules.

Only the city's public listings, the dates and the free hours are sent: never names of people,
notes or anything else from the account."""

import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

TIMEOUT = 60


class Unavailable(Exception):
    pass


def enabled():
    return bool(settings.PLAN_AI_API_KEY)


def _content(reply):
    text = (((reply.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    text = text.strip()
    # Some models wrap JSON in a code fence even when asked not to.
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    return json.loads(text)


def ask_json(system, prompt):
    """The model's answer to a prompt, as the JSON object it was asked for."""
    base = settings.PLAN_AI_BASE_URL.rstrip("/")
    if not (enabled() and base.startswith("https://")):
        raise Unavailable("no AI service set up")
    body = {
        "model": settings.PLAN_AI_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "temperature": 0.5,
    }
    if "googleapis.com" in base:
        # Gemini thinks before answering unless told not to, which is slower and not needed here.
        body["reasoning_effort"] = "none"
    request = urllib.request.Request(  # noqa: S310 (https checked above)
        f"{base}/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {settings.PLAN_AI_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            return _content(json.load(response))
    except urllib.error.HTTPError as error:
        logger.warning("The plan AI refused the request: HTTP %s", error.code)
        raise Unavailable from error
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as error:
        logger.warning("The plan AI couldn't be reached or answered oddly: %s", error)
        raise Unavailable from error
