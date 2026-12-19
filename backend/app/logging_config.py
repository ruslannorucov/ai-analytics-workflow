"""Logging setup for the API process: one readable line per event, on stderr."""

import logging

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=level, format=LOG_FORMAT, force=True)
    # Libraries log a lot at DEBUG; keep their noise down unless they warn.
    for noisy in ("sqlalchemy", "httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
