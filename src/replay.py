"""Replay offsets always refer to the full recording."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def replay_url(url, seconds):
    if not url:
        return None
    parts = urlsplit(url)
    params = [
        (k, v) for k, v in parse_qsl(parts.query) if k not in ("t", "start", "end")
    ]
    params.append(("t", f"{seconds}s"))
    return urlunsplit(parts._replace(query=urlencode(params), fragment=""))
