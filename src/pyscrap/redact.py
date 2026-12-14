"""Hide secrets in a URL or an error text before the request log stores it (PLAN 4.2)."""

import re
from urllib.parse import unquote_plus

_SECRET_NAME = re.compile(r"key|token|secret|sig|password|auth", re.IGNORECASE)
# A value stops at the next separator, so the param of a nested URL also matches.
# %25 is an encoded %, so %253F and %25253F are also separators (up to 3 encodings).
_ENC = r"%(?:25){0,2}"
_SEP = rf"[?&;#]|{_ENC}(?:3F|26|23)"
_EQ = rf"=|{_ENC}3D"
_PARAM = re.compile(rf"({_SEP})((?:(?!{_EQ}|{_SEP})\S)+)({_EQ})((?:(?!{_SEP})\S)*)", re.I)
# Greedy up to the last @ before the path, like urlsplit, so a password with @ is hidden.
_USERINFO = re.compile(r"(?<=://)[^/?#\s]+@")


def _param(match: re.Match) -> str:
    name = match[2]
    for _ in range(3):
        name = unquote_plus(name)
    if _SECRET_NAME.search(name):
        return f"{match[1]}{match[2]}{match[3]}***"
    return match[0]


def redact(text: str | None) -> str | None:
    """Replace the userinfo and the values of secret query params with ***."""
    if text is None:
        return None
    return _PARAM.sub(_param, _USERINFO.sub("***@", text))
