# Design and Evaluation of an IoT Liquid-Filling Station with Adaptive Weight Control

[Open the lab in your browser](https://jeanwitchleyder.github.io/smart-liquid-filling-station/) · [Run the local stack](#installation) · [Inspect the results](#experimental-results) · [Download the recorded attempts](artifacts/evaluation/attempts.csv)

**All measurements are simulated.** The experiment compares four pump cutoff rules for an 80 g fill. Across 240 simulated attempts, linear regression produced the lowest pooled mean absolute error. The calibrated timer placed more bottles within ±1 g, including every bottle in the delayed and noisy condition.

![Fill Lab overview showing a simulated fill, the scale trace and recorded controller metrics](docs/images/overview.png)

## Project overview

Fill Lab runs a simulated plant, local controllers and an IoT monitoring stack. A student can start a batch, observe the difference between scale readings and liquid quantity, and inspect a completed bottle down to its pump stop time. The [browser edition](https://jeanwitchleyder.github.io/smart-liquid-filling-station/) is the same dashboard with the same Python station, controllers and model running in the visitor's browser. It requires no sign-in or installation. See [Browser edition](#browser-edition) for what differs from the local stack.

## Manufacturing problem

A pump can keep delivering liquid after its stop command. Sensor delay and filtering can also make the reported mass lag behind the bottle. Waiting until the scale reads exactly 80 g can therefore overfill a container. A timer avoids dependence on the scale but responds poorly to changes in flow rate.

## Research objectives

1. Quantify error, signed bias, cycle duration and tolerance compliance under matched disturbances.
2. Compare a calibrated timer and two feedback rules with a learned estimate of residual mass.
3. Identify conditions where the controller selected by average error differs from the controller selected by tolerance compliance.

## Industrial applications

Potential applications include dosing detergents, filling beverage containers and dispensing process liquids. The simulation illustrates how to assess drift after a flow change and compare waste against throughput. It provides no evidence of suitability for a specific product, production line or regulated process.

## System architecture

```mermaid
flowchart LR
    Browser[React dashboard] <-->|HTTP and SSE| API[PHP API]
    API <--> DB[(MySQL)]
    DB <--> Gateway[Python gateway]
    Gateway <-->|MQTT| Broker[Mosquitto]
    Broker <-->|MQTT| Worker[Station worker]
    Worker <--> Spool[(SQLite spool)]
    Worker --> Control[Local controller]
    Control -->|Pump command| Plant[Simulated plant]
    Plant -->|Delayed scale| Control
    DB <--> Paired[Paired simulation worker]
    Paired --> Engine[Same simulator and controller classes]
    Study[Offline study] -->|Verified import| DB
```

The station advances the plant and controller locally, independently of browser and broker round trips. The gateway publishes expiring commands and persists results. A worker acknowledgment confirms execution. The worker buffers completed results during MQTT outages and retries until receipt. The paired comparison has its own worker and MySQL command queue.

## Technology stack

| Layer | Implementation and location |
| --- | --- |
| Simulation and control | Python 3.9, [plant](python/filling/plant.py), [state machine](python/filling/simulation.py), [controllers](python/filling/controllers.py) |
| Messaging and storage | Mosquitto 2.0.22, Paho MQTT, SQLite, PyMySQL and MySQL 8.0 |
| HTTP | PHP 8.4, PDO, JSON, server-sent events and polling in [backend](backend) |
| Dashboard | React 19, Vite 7, Three.js, React Three Fiber and SVG charts in [frontend](frontend/src) |
| Learning and evaluation | NumPy, scikit-learn 1.6.1 and Matplotlib, pinned in [requirements.lock](requirements.lock) |
| Verification | [pytest](tests), [Node and Chrome tests](frontend/tests), [reproduction scripts](scripts) |

## How the filling station works

```mermaid
flowchart LR
    A[Position bottle] --> B[Tare scale] --> C[Start pump]
    C --> D[Sample and filter]
    D --> E{Cutoff reached?}
    E -->|No| D
    E -->|Yes| F[Stop pump]
    F --> G[Residual flow and settling]
    G --> H[Record reference and classify]
    H --> I[Remove bottle]
    I -->|More fills| A
    D -->|Fault| J[Stop and log fault]
    G -->|Timeout| J
```

The plant advances every 0.01 s. The station samples at 20 Hz and reports telemetry at 10 Hz. The scale averages tare readings and filters subsequent samples. After the pump stops, the station waits for a stable measurement. A separate simulated reference balance supplies the evaluation mass. Only the evaluator and visualization can inspect simulator truth.

## Interactive 3D simulation

In **3D Simulation**, select a conventional controller, scenario and number of pairs. Both stations share the same disturbance seed for each pair. Drag to orbit, scroll to zoom and double-click to restore the camera. Use the camera buttons to isolate a station. Pause, change speed, inspect a bottle or enter presentation mode. Reduced WebGL support leaves the readings and plots available.

The bottle level follows simulated liquid mass with an assumed density of 1 g/mL. The plotted scale uses delayed sensor data. The visualization never drives the controller. For the public replay, [the exporter](scripts/export_replay.py) reconstructs the visual samples and verifies each scale trace and final outcome against the archived study.

## Machine learning implementation

```mermaid
flowchart TD
    A[120 simulated development batches] --> B[Split by batch]
    B --> C[Train on 84 batches]
    B --> D[Validate on 18 batches]
    C --> E[Mean, linear and forest candidates]
    E --> F[Select simplest within 0.05 g of minimum validation MAE]
    D --> F
    F --> G[Freeze JSON predictor]
    B --> H[18 held-out predictor batches]
    G --> I[Score residual estimates]
    H --> I
    G --> J[Separate 240-attempt closed-loop study]
```

The [development dataset](artifacts/dataset) contains 2,400 simulated attempts and 2,382 usable labels. The label is the **settled station reading minus the station reading at cutoff**. Features are current filtered mass, slope and population standard deviation over the last 0.5 s, elapsed filling time and target mass. The controller never receives future readings, latent plant parameters or the final reference.

The selected [linear model](artifacts/models/selected/model.json) had validation residual MAE of 0.496321 g and held-out residual MAE of 0.412033 g across 357 labels. These are prediction errors. The table below measures completed bottle errors. See the [model card](MODEL_CARD.md) and [metadata](artifacts/models/selected/metadata.json) for split identities, candidate scores and training conditions.

At each valid decision, the worker bounds the predicted residual to 0–8 g and stops when `measured_g >= target_g - bounded_residual_g`. The model loader verifies the feature order and artifact digest. Missing history, an unavailable predictor or failed inference uses the fixed threshold. The model is a data-only JSON artifact.

## Controller comparison

| Controller | Pump stop rule |
| --- | --- |
| Timer | Stop after target divided by the calibrated flow coefficient. Calibration used ten simulated six-second runs. |
| Fixed weight | Stop at the first filtered reading at or above the target. |
| Adaptive weight | Start at target. After each completed fill, subtract half the settled scale error from the previous cutoff. Clamp to target − 8 through target + 3 g. Reset at the start of a block. |
| Machine learning | Estimate the residual from the current fill and update the cutoff on each eligible sample. |

## Experimental methodology

The [frozen study](artifacts/evaluation/frozen.json) sets an **80 g target and ±1 g inclusive tolerance**. Each controller ran four blocks of five fills per scenario. Three scenarios × four controllers × four blocks × five fills give **240 attempts**. Each set of four controllers faced the same seed at the same scenario, block and ordinal. Block execution order was randomized. All attempts completed.

| Scenario | Simulated conditions |
| --- | --- |
| Nominal | 12 g/s nominal flow, 0.08 s actuator delay, 0.10 s sensor delay and 0.15 g noise standard deviation |
| Flow shift | Flow factor falls from 1.0 to 0.8 at fill 3 of each five-fill block |
| Delayed and noisy | Both delays increase to 0.18 s and noise standard deviation to 0.30 g, outside the training range |

Signed error equals synthetic reference mass minus target. MAE averages absolute errors. Bias averages signed errors, so positive bias means overfill. Cycle time covers positioning through removal in simulated seconds. Compliance counts completed attempts within tolerance divided by all scheduled attempts. Error metrics use completed fills only.

## Experimental results

**Simulated closed-loop results**, pooled across three scenarios. Values are rounded from [summaries.csv](artifacts/evaluation/summaries.csv).

| Controller | MAE (g) | Bias (g) | Median cycle (s) | Within ±1 g | Compliance |
| --- | ---: | ---: | ---: | ---: | ---: |
| Timer | 3.457 | −2.820 | 9.71 | 48/60 | 80.0% |
| Fixed weight | 4.962 | +4.962 | 10.21 | 0/60 | 0.0% |
| Adaptive weight | 1.918 | +1.900 | 9.96 | 25/60 | 41.7% |
| Machine learning | 1.030 | +1.018 | 9.86 | 40/60 | 66.7% |

| Simulated fills within tolerance | Timer | Fixed | Adaptive | ML |
| --- | ---: | ---: | ---: | ---: |
| Nominal | 20/20 | 0/20 | 8/20 | 20/20 |
| Flow shift | 8/20 | 0/20 | 12/20 | 20/20 |
| Delayed and noisy | 20/20 | 0/20 | 5/20 | 0/20 |

The timer missed 12 shifted-flow fills and had a flow-shift MAE of 9.567 g. ML kept all 20 shifted-flow fills within tolerance but missed all 20 delayed and noisy fills. A controller chosen to minimize average error would therefore differ from one chosen to maximize compliance in this study.

[Raw attempts](artifacts/evaluation/attempts.csv) · [Block metrics](artifacts/evaluation/blocks.csv) · [Scale traces](artifacts/evaluation/traces.json.gz) · [Exploratory sensitivity checks](artifacts/evaluation/sensitivity.csv)

## AI lab

The **AI Lab** page and [docs/10_AI_LAB.md](docs/10_AI_LAB.md) add six machine-learning studies, all reproducible with `python -m filling ai-lab --config config/ai_lab.json --output artifacts/ai`. Model selection uses validation error only, and a confirmation study with 60 new seeds per controller checks every closed-loop result.

![AI Lab page with the model leaderboard and headline results](docs/images/ai-lab.png)

| Study | Result (simulated) |
| --- | --- |
| Model leaderboard | Ten models (mean, linear regression, random forest, gradient boosting, neural network) × two feature sets. With the original five features every model reaches 40/60 within ±1 g. |
| Physics-informed model | Adds the flow and in-flight mass from a 2 s line fit of the scale. **57/60 within ±1 g** (was 40/60) and 17/20 delayed and noisy fills (was 0/20), with no delayed data in training. Confirmation seeds: 57/60. Now the default production model. |
| Live anomaly detection | Robust covariance plus a learned flow range scores every sample. Caught 144/144 injected faults on held-out plants, partial clogs in a median 0.52 s that the existing rules never catch, with 0 false alarms on 72 normal fills. |
| Waste and cost | Product given away per 100,000 bottles: 496 kg fixed weight, 102 kg original ML, **42 kg** physics-informed ML. The timer gives away 32 kg but rejects 20,000 underfilled bottles. |
| Explainability | Permutation importance for every model and a live breakdown of each pump-stop prediction. |
| Reinforcement learning | A Q-learning agent learned a stop policy by trial and error (error 1.28 g → 0.33 g). 40/60 within ±1 g: like the tree models it cannot extrapolate to the delayed scenario. |

## Dashboard screenshots

Chrome captured these screens from the running local stack using [capture-study.mjs](frontend/tests/capture-study.mjs). Production and history include simulated test batches separate from the frozen experiment. Select any image to inspect the full resolution.

| Live production | Interactive station |
| --- | --- |
| ![Production monitoring a simulated ML fill](docs/images/production.png) | ![Single 3D station and paired readings](docs/images/station.png) |
| **Conventional versus ML** | **Experiment comparison** |
| ![Paired stations paused during a simulated fill](docs/images/comparison.png) | ![Controller metrics and error distributions](docs/images/experiments.png) |
| **Fill history** | **Machine learning model** |
| ![Recorded simulated fills and filters](docs/images/history.png) | ![Model registry and residuals](docs/images/models.png) |

## Browser edition

The public site runs the full dashboard: Production, 3D Simulation, Experiments, History, AI Model and AI Lab all work, including new batches, ML inference, live anomaly alerts, pause, speed, abort, fault injection and CSV exports. [browser.py](python/filling/browser.py) loads the unchanged station worker, controllers, plant, model loader and paired comparison in [Pyodide](https://pyodide.org) (Python compiled to WebAssembly) and answers the dashboard's API requests with the same shapes and validation rules as the PHP service.

| | Local stack | Browser edition |
| --- | --- | --- |
| Simulator, controllers, model | Python 3.9 processes | The same Python files in Pyodide |
| Commands and telemetry | MQTT through Mosquitto | In-memory queue inside the page |
| Storage | MySQL, shared by every browser | IndexedDB, private to one browser |
| Frozen study and model | Imported and verified once | Verified on every page load |
| First load | Instant after setup | About 14 MB of files, cached by the browser afterwards |

The browser edition starts with four five-fill batches and one paired comparison, generated by the same code when the site is built. `frontend/tests/cloud-lab.test.js` reruns all 240 study attempts in Pyodide and matches every recorded reference mass exactly. Build it with `./scripts/build-cloud.sh` and serve `frontend/dist-cloud` over HTTP. The earlier recorded replay is kept at `replay/`.

## Installation

The verified native setup uses an Apple Silicon M3 Mac with 8 GB RAM, Xcode Command Line Tools with Python 3.9.6, Node.js 26 with npm, and MAMP providing MySQL 8.0.44, PHP 8.4.15 with PDO MySQL and OpenSSL headers. Install these prerequisites first. MAMP's servers can stay stopped. See [runtime paths](scripts/runtime.sh) for overrides if your binary locations differ. Use a short local directory path without spaces for the MySQL socket and broker configuration.

```sh
git clone https://github.com/JEANWitchLeyder/smart-liquid-filling-station.git
cd smart-liquid-filling-station
./scripts/start.sh
```

Open [the local dashboard](http://127.0.0.1:18080/) after the startup message. The first run needs internet access. It creates a virtual environment, installs locked dependencies, builds Mosquitto and the dashboard, generates private credentials from [.env.example](.env.example), initializes a project-local MySQL database, runs both migrations, verifies and imports the study, registers the model and starts the services. Leave `.env` absent on first launch. The blank example contains no credentials.

The HTTP, MySQL and MQTT listeners use loopback ports 18080, 13306 and 11883. For conflicts set `FILLING_HTTP_PORT`, `FILLING_DB_PORT` and `FILLING_MQTT_PORT` before **first** launch. Stop with Ctrl+C. Restart with `./scripts/start.sh`. Logs and local state stay in `.local/`. Keep the credentials with that database. The native stack is intended for a trusted local machine. Docker is not required.

## Usage and reproduction

- **Overview** displays a live fill or a recent recording when available. Start a batch first on a new installation.
- **Production** accepts targets of 20–200 g and batches of 1–100. Try five adaptive fills with Flow shift, then compare the third fill with the fifth. Commands display worker confirmation.
- **History** filters local production records and exports CSV. **Experiments** presents the imported study. **AI Model** shows model metadata and recorded predictions.
- **AI Lab** shows the leaderboard, the delayed-fill fix, explainability, anomaly detection, waste and cost, and the RL agent. In Production, start a Fault demonstration batch and inject **Partial clog** or **Scale noise burst** to see the live AI anomaly alert.

From the project root after installation, run the following in another terminal.

```sh
export PYTHONPATH=python
.venv/bin/python -m pytest -q
npm --prefix frontend test
.venv/bin/python scripts/verify_evaluation.py
.venv/bin/python scripts/reproduce.py
.venv/bin/python -m filling train --dataset artifacts/dataset --output artifacts/scratch/model
cmp artifacts/scratch/model/selected/model.json artifacts/models/selected/model.json
```

The verification script checks file digests and recomputes metrics. The reproduction script re-executes the original per-trial seeds in the recorded order and compares all simulated observations and results. The public archive omits the private parent seed. Its identifiers and integrity hashes were regenerated consistently. The master seed in `config/evaluation.json` is for **new experiments**. The original export recorded `HEAD` as its source revision, so use the archived source digest and the release tag for provenance.

To test a running, idle station, `PYTHONPATH=python .venv/bin/python scripts/check_model.py` creates one simulated ML fill. With Google Chrome installed, `node frontend/tests/comparison-browser.mjs` checks paired runs. To build the standalone replay, use `./scripts/build-replay.sh` and serve `frontend/dist-replay` over HTTP. See [verification notes](docs/VERIFICATION.md).

## API documentation

The local base URL is `http://127.0.0.1:18080/api`. JSON responses contain `data` and `meta.request_id` or an `error` object. CSV downloads and event streams use their own content types. The browser obtains a local control token from `GET /bootstrap` and sends it as `X-Filling-Token` with JSON POST requests. Keep this interface on loopback.

| Method and path | Purpose |
| --- | --- |
| `GET /health`, `/station`, `/station/trace`, `/scenarios` | Database health, current station, chart data and scenario choices |
| `POST /jobs`, `GET /jobs/{id}` | Queue one production batch or inspect it |
| `POST /jobs/{id}/commands`, `GET /commands/{id}` | Pause, resume, change speed, stop after current, abort, inject or reset a fault, then check the acknowledgment |
| `GET /events`, `/events/poll` | Server-sent events and polling fallback |
| `GET /fills`, `/fills/export`, `/fills/{id}`, `/fills/{id}/trace`, `/fills/{id}/evaluator` | Paginated history, CSV and per-bottle evidence |
| `GET /experiments`, `/experiments/{id}`, `/experiments/{id}/export` | Study metadata, summaries and downloads |
| `GET /models`, `/models/{id}/predictions` | Registered predictors and residual records |
| `GET /ai-lab` | AI lab report: leaderboard, closed-loop results, anomaly detection, costs, explanation and RL |
| `GET` or `POST /comparisons`, `GET /comparisons/{id}` | List, create or inspect paired simulations |
| `POST /comparisons/{id}/commands`, `GET /comparisons/commands/{id}` | Control and confirm paired playback |
| `GET /comparisons/{id}/bottles/{bottleId}`, `/comparisons/{id}/export` | Individual traces and paired CSV |

Example request body for `POST /jobs`

```json
{"target_g":80,"controller":"adaptive","scenario_id":"flow_shift","batch_size":5,"model_id":null}
```

For `ml`, supply the registered model ID. A queued request is pending until its command is acknowledged. See [production routes](backend/src/Api.php), [comparison routes](backend/src/ComparisonApi.php) and [MQTT contracts](contracts).

## Database architecture

[Migration 001](migrations/001_initial.sql) links stations to jobs, jobs to commands and fills, and models to their predictions. Experiments group jobs through `experiment_jobs`. Telemetry, processed event IDs and browser events support monitoring, deduplication and reconnects. [Migration 002](migrations/002_comparisons.sql) separates paired runs, worker state, commands and bottles. The station's SQLite spool is local recovery storage. Timestamps are stored in UTC and displayed in Asia/Taipei.

## Limitations

The study covers a single target, three simulated scenarios and four short blocks per condition. Its noise, delays, density and reference errors are assumptions. Predictor accuracy outside the development range is uncertain. The browser edition keeps records only in the visitor's browser and does not exercise MQTT, MySQL or PHP; use the local stack to test the IoT transport. The local setup was tested on macOS. Other platforms and sustained GPU performance have not been validated.

## Future physical hardware integration

A hardware study could implement the [scale and actuator interface](python/filling/plant.py), calibrate the scale against independent reference masses and characterize actual pump delay and flow. A separate physical validation protocol should evaluate repeatability, operating limits and fault handling before deployment. Hardware observations would need their own labels and analysis.

## References

- [OASIS MQTT specifications](https://mqtt.org/mqtt-specification/) and [Eclipse Paho Python client](https://eclipse.dev/paho/files/paho.mqtt.python/html/index.html)
- [scikit-learn linear regression](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html)
- [Three.js documentation](https://threejs.org/docs/) and [third-party notices](THIRD_PARTY.md)
- [GitHub Pages hosting](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)

## Author and academic affiliation

**JEAN Witch Leyder** · Department of Informatics, Yuan Ze University  
Smart Manufacturing · Instructor IHSAN ULLAH

Presentation QR codes for the [demo PNG](docs/qr/demo.png), [demo SVG](docs/qr/demo.svg), [repository PNG](docs/qr/repository.png) and [repository SVG](docs/qr/repository.svg).
