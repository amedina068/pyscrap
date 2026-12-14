"""The one source of the current time. Tests replace `now` to freeze the clock."""

from datetime import UTC, datetime


def now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def month() -> str:
    """The usage bucket of the current UTC month, for example 2026-12."""
    return now().strftime("%Y-%m")
