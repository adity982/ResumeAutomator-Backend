"""Run with python -m app.refresh_feed from any scheduler. Fetches only boards that are due."""
import logging

from .config import settings
from .services import feed

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    settings.validate()
    print(feed.refresh())
