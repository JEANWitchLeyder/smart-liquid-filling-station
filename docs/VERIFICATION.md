# Release verification

All observations below are simulated. The release was checked on an Apple Silicon M3 Mac with 8 GB RAM. Tests used disposable, project-local databases and loopback ports distinct from the working installation.

| Check | Evidence |
| --- | --- |
| Native startup | A clean checkout and a fresh public GitHub clone installed the dependencies, initialized MySQL, applied migrations 001 and 002, imported 240 attempts and launched both workers, the gateway, broker and HTTP service. |
| Automated tests | 32 Python and 6 Node tests passed. |
| Model | Training on the included dataset reproduced the selected JSON byte for byte. A live station job used the registered model without fallback. |
| Evaluation | Independent CSV checks covered 60 paired seeds and 16 aggregate rows. Re-execution matched all 240 results and scale traces, 48 block summaries and the reported aggregate metrics. |
| Local browser | A five-fill batch, worker acknowledgments, SSE, polling, mobile keyboard navigation, CSV, history, model details and scenario filtering passed in Chrome. |
| Paired view | Checked WebGL rendering, both camera presets, presentation mode, pause, speed, resume, stale connections, paired identities, cancellation, exports and the WebGL fallback. |
| Recovery | Verified concurrent-start rejection, expired commands, broker interruption and spool recovery, station restart, fault resets and SSE replay. |
| Public demonstration | Signed-out Chrome played the GitHub Pages replay, scrubbed time, changed baseline, scenario and trial, checked mobile sizing and made no requests to the local API. |
| Documentation | Seven high-resolution Chrome screenshots. Three Mermaid diagrams rendered locally. Both QR codes decoded from PNG and SVG. |

## Additional checks

Run these from the project root with the local station idle. Each command may create simulated records. Browser scripts expect Google Chrome in the default macOS location or a path in `FILLING_CHROME`. For a nondefault HTTP port, set `FILLING_BASE_URL` to the local origin.

```sh
node frontend/tests/browser.mjs
node frontend/tests/browser.mjs --compare
node frontend/tests/comparison-browser.mjs
node frontend/tests/controls-browser.mjs
node frontend/tests/replay-browser.mjs https://jeanwitchleyder.github.io/smart-liquid-filling-station/
```

For the interruption suite use a separate disposable installation. Start it with `./scripts/start.sh --integration-control` and run `PYTHONPATH=python .venv/bin/python scripts/reliability.py` from another terminal in that checkout. This test deliberately interrupts the project's broker and station. Do not use it during a demonstration.

## Interpretation

The public replay is a read-only projection of the archived simulation. GitHub Pages serves the frontend assets and measurements. The PHP service, MQTT broker, MySQL database and Python workers remain local. Software WebGL checks establish functional rendering only. There is no hardware validation or sustained GPU benchmark.
