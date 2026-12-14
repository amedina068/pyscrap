"""Hide secrets in a URL or an error text before the request log stores it (PLAN 4.2)."""

import re
from urllib.parse import unquote_plus

_SECRET_NAME = re.compile(r"key|token|secret|sig|password|auth", re.IGNORECASE)
# A value stops at the next separator, so the param of a nested URL also matches.
_SEP = r"[?&;#]|%3F|%26"
_PARAM = re.compile(
    rf"({_SEP})((?:(?!%3D|{_SEP})[^=\s])+)(=|%3D)((?:(?!{_SEP})\S)*)", re.IGNORECASE
)
# Greedy up to the last @ before the path, like urlsplit, so a password with @ is hidden.
_USERINFO = re.compile(r"(?<=://)[^/?#\s]+@")


def _param(match: re.Match) -> str:
    if _SECRET_NAME.search(unquote_plus(match[2])):
        return f"{match[1]}{match[2]}{match[3]}***"
    return match[0]


def redact(text: str | None) -> str | None:
    """Replace the userinfo and the values of secret query params with ***."""
    if text is None:
        return None
    return _PARAM.sub(_param, _USERINFO.sub("***@", text))
