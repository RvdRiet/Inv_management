"""Vercel serverless entry: Flask app for all HTTP routes."""

from __future__ import annotations

import os
import sys

_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)

from app import create_app

app = create_app()
