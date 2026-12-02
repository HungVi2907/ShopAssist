"""URL checks shared by catalog response producers and clients."""

import json
from urllib.parse import urlsplit


def http_url(value: object) -> str | None:
    """Return a trimmed absolute HTTP(S) URL with a hostname."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    try:
        url = urlsplit(cleaned)
        if url.scheme in ("http", "https") and url.hostname:
            return cleaned
    except ValueError:
        return None
    return None


def primary_image_url(value: object) -> str | None:
    """Return the first usable image URL from a plain URL or a JSON list."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not (cleaned.startswith("[") and cleaned.endswith("]")):
        return http_url(cleaned)

    try:
        images = json.loads(cleaned)
    except (ValueError, RecursionError):
        return None
    for image in images:
        if url := http_url(image):
            return url
    return None
