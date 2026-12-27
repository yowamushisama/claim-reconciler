"""Entry point for Vercel, which looks for a FastAPI `app` here."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from web.app import app  # noqa: E402, F401
