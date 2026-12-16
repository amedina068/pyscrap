import pytest

from pyscrap.redact import redact


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://example.com/a?api_key=S3NT&q=1", "https://example.com/a?api_key=***&q=1"),
        ("https://u:pw@example.com/?X-Sig=a&AUTH=b", "https://***@example.com/?X-Sig=***&AUTH=***"),
        ("at http://example.com/?token=t#top", "at http://example.com/?token=***#top"),
        ("https://example.com/?page=2&q=key", "https://example.com/?page=2&q=key"),
        ("https://example.com/?next=a@b", "https://example.com/?next=a@b"),
        (
            'to "http://example.com/?token=t", waiting',
            'to "http://example.com/?token=***", waiting',
        ),
        (None, None),
    ],
)
def test_secret_values_and_userinfo_become_stars(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("https://example.com/?next=https://y/?token=S4", "S4"),
        ("https://example.com/?a=1?token=S12", "S12"),
        ("https://example.com/cb#access_token=S3", "S3"),
        ("https://example.com/?api_k%65y=S2", "S2"),
        ("https://example.com/?r=a%3Ftoken%3DS5", "S5"),
        ("https://u:p@ss@example.com/", "ss@"),
        ("https://example.com/?next=https://y/%253Ftoken%253DS7", "S7"),
        ("https://example.com/?next=%25253Fapi_k%252565y%25253DS9", "S9"),
        ("https://example.com/?q=1%23token=S8", "S8"),
        ("https://example.com/?sig=S1,S10&q=1", "S10"),
    ],
)
def test_hard_cases_keep_no_secret(text, secret):
    assert secret not in redact(text)
    assert "***" in redact(text)
