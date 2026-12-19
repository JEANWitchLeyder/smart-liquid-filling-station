#!/bin/sh
# Build the public edition: the full dashboard with the lab running in the browser (Pyodide),
# plus the recorded replay under replay/.
set -eu
cd "$(dirname "$0")/.."
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
(cd frontend && ./node_modules/.bin/vite build --config replay/vite.config.js)
PYTHONPATH=python "$PY" scripts/export_replay.py
cat docs/licenses/react-three-fiber.txt >> frontend/dist-replay/licenses.md
(cd frontend && VITE_CLOUD=1 ./node_modules/.bin/vite build --base ./ --outDir dist-cloud --emptyOutDir)
"$PY" scripts/build_cloud.py
