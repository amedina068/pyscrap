import pytest

from pyscrap.redact import redact


@pytest.mark.parametrize(
    "text, expected",
    [
        ("https://example.com/a?api_key=S3NT&q=1", "https://example.com/a?api_key=***&q=1"),
        ("https://u:pw@example.com/?X-Sig=a&AUTH=b", "https://***@example.com/?X-Sig=***&AUTH=***"),
        ("at http://example.com/?token=t#top", "at http://example.com/?token=***#top"),
        ("https://example.com/?page=2&q=key", "https://example.com/?page=2&q=key"),
        ("https://example.com/?next=a@b", "https://example.com/?next=a@b"),
        (None, None),
    ],
)
def test_secret_values_and_userinfo_become_stars(text, expected):
    assert redact(text) == expected
