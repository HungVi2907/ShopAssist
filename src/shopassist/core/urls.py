"""URL checks shared by catalog response producers and clients."""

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
