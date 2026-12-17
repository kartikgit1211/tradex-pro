"""FastAPI backend package for TRADEX PRO."""

from api.app import create_app
from api.config import Settings

__all__ = ["Settings", "create_app"]
