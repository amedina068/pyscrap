"""The Cloudflare flow: the deadline, the state caps, the shutdown, the page reads and the cookies."""

import asyncio
import time

import pytest
from curl_cffi import CurlOpt
from fixtures.target import CHALLENGE
from playwright.async_api import Error as PlaywrightError

from pyscrap import cloudflare, fetch, guard
from pyscrap.config import settings


async def ends_at_the_deadline(waiter, limit: float = 1.0) -> None:
    """Run `waiter`, which must give a timeout FetchError before `limit` seconds."""
    started = time.monotonic()
    with pytest.raises(fetch.FetchError) as error:
        await asyncio.wait_for(waiter, 3)
    assert error.value.kind == fetch.TIMEOUT
    assert time.monotonic() - started < limit


class FakeContext:
    def __init__(self, cookies: list[dict] | None = None) -> None:
        self.cookie_list, self.closed = cookies or [], False

    async def route(self, *args) -> None:
        pass

    async def cookies(self, url: str) -> list[dict]:
        return self.cookie_list

    async def close(self) -> None:
        self.closed = True


class FakePage:
    """A Camoufox page with no challenge. Each read raises `error` when it is set."""

    url = "http://example.com/"

    def __init__(self, html: str = "<p>ok</p>", error: Exception | None = None) -> None:
        self.html, self.error, self.context, self.waits = html, error, FakeContext(), []

    async def goto(self, url: str, **options) -> None:
        return None

    async def evaluate(self, expression: str) -> str:
        if self.error:
            raise self.error
        return "Example"

    async def content(self) -> str:
        if self.error:
            raise self.error
        return self.html

    def set_default_timeout(self, ms: float) -> None:
        pass

    async def wait_for_timeout(self, ms: float) -> None:
        self.waits.append(ms)
        await asyncio.sleep(ms / 1000)


class ReloadingPage(FakePage):
    """The challenge is gone, but the page content is never ready."""

    async def content(self) -> str:
        raise PlaywrightError("the page navigated")


def use_page(monkeypatch, page: FakePage) -> None:
    class Browser:
        async def new_page(self, **options) -> FakePage:
            return page

    async def get_browser() -> Browser:
        return Browser()

    monkeypatch.setattr(cloudflare, "_get_browser", get_browser)


async def challenge_answer(url, headers, timeout, **options) -> fetch.Result:
    return fetch.Result(403, url, CHALLENGE, "text/html", CHALLENGE.decode())


# --- The deadline ----------------------------------------------------------------------


async def test_a_wait_for_a_stealth_slot_ends_at_the_deadline():
    cloudflare._slots = asyncio.Semaphore(1)
    await cloudflare._slots.acquire()
    deadline = time.monotonic() + 0.2
    await ends_at_the_deadline(cloudflare.browse("http://example.com/", {}, deadline))


async def test_a_slow_dns_answer_in_camoufox_ends_at_the_deadline(monkeypatch):
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()

    async def resolve(host: str) -> list[str]:
        await asyncio.sleep(10)
        return ["93.184.216.34"]

    monkeypatch.setattr(guard, "resolve", resolve)
    deadline = time.monotonic() + 0.2
    await ends_at_the_deadline(cloudflare.browse("http://slow-dns.example.com/", {}, deadline))


async def test_a_wait_for_the_solve_lock_ends_at_the_deadline(monkeypatch):
    monkeypatch.setattr(cloudflare, "fetch_http", challenge_answer)
    url, host = "http://example.com/", "example.com"
    lock = cloudflare._solve_locks.setdefault((host, cloudflare.DIRECT), asyncio.Lock())
    async with lock:  # Another request solves the challenge.
        await ends_at_the_deadline(cloudflare.fetch_plain(url, host, {}, 0.2))
        deadline = time.monotonic() + 0.2
        await ends_at_the_deadline(cloudflare.fetch_plain(url, host, {}, 60, deadline=deadline))


# --- The state caps --------------------------------------------------------------------


async def test_the_stealth_marks_forget_the_expired_hosts():
    old = ("old.example.com", cloudflare.DIRECT)
    cloudflare._stealth_until[old] = time.time() - 1
    cloudflare._solve_locks[old] = asyncio.Lock()
    cloudflare.mark_stealth_host("new.example.com")
    assert list(cloudflare._stealth_until) == [("new.example.com", cloudflare.DIRECT)]
    assert old not in cloudflare._solve_locks


def test_the_stealth_marks_keep_at_most_the_cap(monkeypatch):
    monkeypatch.setattr(cloudflare, "HOST_CACHE_MAX", 2)
    hosts = [f"{n}.example.com" for n in range(4)]
    for host in [*hosts, hosts[2]]:  # A second mark moves the host to the end.
        cloudflare.mark_stealth_host(host)
    assert [host for host, _ in cloudflare._stealth_until] == [hosts[3], hosts[2]]


async def test_a_host_with_a_held_solve_lock_keeps_its_mark(monkeypatch):
    monkeypatch.setattr(cloudflare, "HOST_CACHE_MAX", 1)
    key = ("a.example.com", cloudflare.DIRECT)
    cloudflare.mark_stealth_host("a.example.com")
    async with cloudflare._solve_locks.setdefault(key, asyncio.Lock()):
        cloudflare.mark_stealth_host("b.example.com")
        assert key in cloudflare._stealth_until
        assert key in cloudflare._solve_locks


async def test_the_clearances_keep_at_most_the_cap(monkeypatch):
    monkeypatch.setattr(cloudflare, "HOST_CACHE_MAX", 2)
    for n in range(3):
        cookie = {"name": "cf_clearance", "value": "v", "domain": f".{n}.example.com"}
        await cloudflare._keep_cookies(FakeContext([cookie]), "http://example.com/", "ua", "direct")
    assert [c.domain for c in cloudflare._clearances] == [".1.example.com", ".2.example.com"]


# --- Shutdown --------------------------------------------------------------------------


class Step:
    def __init__(self, name: str, calls: list[str], fails: bool) -> None:
        self.name, self.calls, self.fails = name, calls, fails

    async def run(self, *args) -> None:
        self.calls.append(self.name)
        if self.fails:
            raise RuntimeError(f"the {self.name} close failed")

    close = __aexit__ = run


@pytest.mark.parametrize("failing", ["egress", "camoufox"])
async def test_a_failed_close_step_does_not_skip_the_other_step(failing):
    calls: list[str] = []
    cloudflare._egress = Step("egress", calls, failing == "egress")
    cloudflare._camoufox = Step("camoufox", calls, failing == "camoufox")
    with pytest.raises(RuntimeError, match=failing):
        await cloudflare.close()
    assert calls == ["egress", "camoufox"]
    assert cloudflare._egress is None
    assert cloudflare._camoufox is None


# --- The page reads and the HTML cap ---------------------------------------------------


async def test_a_reloading_camoufox_page_is_read_again_only_until_the_deadline(monkeypatch):
    use_page(monkeypatch, ReloadingPage())
    await ends_at_the_deadline(cloudflare.browse("http://example.com/", {}, time.monotonic() + 0.3))


async def test_a_challenge_that_reloads_past_the_deadline_did_not_finish():
    page = FakePage(error=PlaywrightError("the page navigated"))
    with pytest.raises(fetch.FetchError) as error:
        await asyncio.wait_for(cloudflare._wait_past_challenge(page, time.monotonic() + 0.3), 3)
    assert error.value.kind == fetch.CHALLENGE


async def test_only_a_playwright_error_reads_the_camoufox_page_again():
    page = FakePage(error=RuntimeError("a bug"))
    with pytest.raises(RuntimeError):
        await asyncio.wait_for(cloudflare._wait_past_challenge(page, time.monotonic() + 5), 1)
    assert page.waits == []


async def test_a_camoufox_page_larger_than_the_cap_is_a_fetch_error(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 10)
    page = FakePage("é" * 6)
    use_page(monkeypatch, page)
    with pytest.raises(fetch.FetchError) as error:
        await cloudflare.browse("http://example.com/", {}, time.monotonic() + 5)
    assert str(error.value) == "the target sent more than 0 MB"
    assert page.context.closed
    use_page(monkeypatch, FakePage("é" * 5))
    result = await cloudflare.browse("http://example.com/", {}, time.monotonic() + 5)
    assert result.content == ("é" * 5).encode()


# --- The kept cookies ------------------------------------------------------------------


async def test_the_kept_cookies_go_only_to_their_domain(target, monkeypatch):
    port = target.url.rsplit(":", 1)[1]
    # Both names go to the target. curl treats "localhost" in a special way.
    names = [f"{name}:{port}:127.0.0.1" for name in ("a.example.com", "b.example.com")]
    monkeypatch.setattr(fetch, "_pin", lambda url, addresses: {CurlOpt.RESOLVE: names})
    clearance = cloudflare.Clearance(
        ".a.example.com", {"cf_clearance": "abc"}, "ua", time.time() + 600
    )
    cloudflare._clearances.append(clearance)
    url = f"http://a.example.com:{port}/redirect?to=http://b.example.com:{port}/html"
    result = await cloudflare.fetch_plain(url, "a.example.com", {}, 5)
    assert result.status == 200
    assert [r["headers"].get("Cookie") for r in target.requests] == ["cf_clearance=abc", None]


# --- The tasks after a deadline --------------------------------------------------------


async def until_true(check) -> None:
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(0.01)
    pytest.fail("the check did not become true")


@pytest.mark.parametrize("waiter", ["within", "ready"])
async def test_a_late_browser_step_is_kept_until_it_ends(waiter):
    release, closed = asyncio.Event(), asyncio.Event()

    class Late:
        async def close(self) -> None:
            closed.set()

    async def step() -> Late:
        await release.wait()
        return Late()

    with pytest.raises(fetch.FetchError):
        await getattr(fetch, waiter)(time.monotonic() + 0.05, fetch.TIMEOUT, step)
    assert len(fetch._background) == 1
    release.set()
    if waiter == "within":
        await asyncio.wait_for(closed.wait(), 1)  # A late page or context is closed.
    await until_true(lambda: not fetch._background)
