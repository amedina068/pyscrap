"""Hide secrets in a URL or an error text before the request log stores it (PLAN 4.2)."""

import re

_SECRET_NAME = re.compile(r"key|token|secret|sig|password|auth", re.IGNORECASE)
_PARAM = re.compile(r"([?&;])([^=&#\s]+)=([^&#\s]*)")
_USERINFO = re.compile(r"(?<=://)[^/?#@\s]+@")


def redact(text: str | None) -> str | None:
    """Replace the userinfo and the values of secret query params with ***."""
    if text is None:
        return None
    text = _USERINFO.sub("***@", text)
    return _PARAM.sub(lambda m: f"{m[1]}{m[2]}=***" if _SECRET_NAME.search(m[2]) else m[0], text)
