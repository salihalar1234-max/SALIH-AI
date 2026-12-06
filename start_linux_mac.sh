#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
# Optional free web search add-on; continue if the provider dependency is unavailable.
pip install -r requirements-research.txt || echo "Research add-on unavailable; continuing with Wikimedia fallback."
python run.py
