def main() -> None:
    """Start the API server on the host and port from the settings."""
    import logging

    import uvicorn

    from .config import settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The access log is off because the query string holds the api_key.
    # pyscrap.app logs one line per request without the key.
    uvicorn.run(
        "pyscrap.app:app",
        host=settings().host,
        port=settings().port,
        log_level="info",
        access_log=False,
    )
