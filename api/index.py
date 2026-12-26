"""Vercel entry point: expose the FastAPI app for the Python runtime."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("RELAY_DB", "/tmp/relay.db")

from app.main import app  # noqa: E402,F401
