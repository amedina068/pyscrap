"""The proxy pool: validation, encryption, pick, and clearance drop (PLAN 4.3, 4.6)."""

import shutil

import pytest

from pyscrap import proxies
from pyscrap.config import settings

PASSWORD = "proxy-pw-S3CRET"
URL = f"http://proxyuser:{PASSWORD}@127.0.0.1:3128"


async def test_the_password_is_not_in_the_database_and_display_masks_it(database):
    proxy_id = await proxies.add(database, "one", URL)
    [row] = await proxies.list_proxies(database)
    assert (row.id, row.display, row.error) == (
        proxy_id,
        "http://proxyuser:***@127.0.0.1:3128",
        None,
    )
    for path in settings().data_dir.glob("pyscrap.db*"):
        assert PASSWORD.encode() not in path.read_bytes()


@pytest.mark.parametrize(
    "url",
    [
        "socks5://user:password1@127.0.0.1:1080",
        "ftp://127.0.0.1:21",
        "http://user:short@127.0.0.1:3128",
        "http://127.0.0.1:3128/" + "a" * 2048,
        "http://127.0.0.1:3128/\nX-Injected: 1",
        "http://:3128",
        "http://127.0.0.1:99999",
    ],
)
async def test_a_bad_proxy_url_is_refused(database, url):
    with pytest.raises(proxies.ProxyURLError):
        await proxies.add(database, "bad", url)
    assert await proxies.list_proxies(database) == []


async def test_lost_secrets_give_a_typed_error_and_no_crash(database):
    await proxies.add(database, "one", URL)
    shutil.rmtree(settings().data_dir / ".secrets")
    [row] = await proxies.list_proxies(database)
    assert row.error == "Cannot decrypt this proxy. Add it again."
