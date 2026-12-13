#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
(cd frontend && ./node_modules/.bin/vite build --config replay/vite.config.js)
PYTHONPATH=python .venv/bin/python scripts/export_replay.py
# The npm package declares MIT but ships without a separate license text.
cat docs/licenses/react-three-fiber.txt >> frontend/dist-replay/licenses.md
