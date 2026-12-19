# AI lab

**All results are simulated.** The AI lab adds six machine-learning studies to the station. One command rebuilds
every number below and the dashboard's **AI Lab** page:

```sh
PYTHONPATH=python .venv/bin/python -m filling ai-lab --config config/ai_lab.json --output artifacts/ai
```

It takes about 2.5 minutes on one CPU core and writes [report.json](../artifacts/ai/report.json), the anomaly
detector, the physics-informed dataset and two registered models in `artifacts/models/`. The local stack and the
browser edition read the same files (`GET /api/ai-lab`), so both show the same results.

## How the results stay honest

- Training uses only the 120 development batches, with the original split (84 train, 18 validation, 18 test).
- The pipeline first re-runs the four controllers of the frozen study and checks that all 240 attempts match the
  archive exactly. Only then does it evaluate the new models on those same 60 seeds per controller ("study").
- Model selection uses validation residual error only. Closed-loop results never influence the choice.
- A **confirmation study** uses 60 new seeds (seed `20261221`) per controller that no step had seen.
- Every exported JSON model is checked against scikit-learn's own predictions before it is saved.

## 1. Model leaderboard

Ten regressors predict the residual mass that still arrives after the pump stops. Each is run in closed loop on the
60 study fills (20 per scenario).

| Model | Features | Validation MAE (g) | Held-out MAE (g) | Nominal | Flow shift | Delayed & noisy | Within ±1 g | Confirmation |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mean residual (baseline) | Original (5) | 0.752 | 0.657 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| Linear regression | Original (5) | 0.496 | 0.412 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| Random forest | Original (5) | 0.497 | 0.452 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| Gradient boosting | Original (5) | 0.494 | 0.446 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| Neural network (MLP 32-16) | Original (5) | 0.509 | 0.458 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| Mean residual (baseline) | Physics (7) | 0.752 | 0.657 | 20/20 | 20/20 | 0/20 | 40/60 | 40/60 |
| **Linear regression (selected)** | Physics (7) | 0.210 | 0.200 | 20/20 | 20/20 | 17/20 | **57/60** | **57/60** |
| Random forest | Physics (7) | 0.226 | 0.232 | 20/20 | 20/20 | 11/20 | 51/60 | 49/60 |
| Gradient boosting | Physics (7) | 0.216 | 0.210 | 20/20 | 20/20 | 8/20 | 48/60 | 48/60 |
| Neural network (MLP 32-16) | Physics (7) | 0.220 | 0.201 | 20/20 | 20/20 | 14/20 | 54/60 | 53/60 |

With the original features, every model from a constant to a neural network ends at 40/60. Better features mattered
more than a bigger model.

## 2. Fixing the delayed and noisy failure

The original model failed all 20 delayed and noisy fills because their pump and sensor delays exceed every training
example, so more liquid is in flight when the pump stops. The physics-informed model adds two features from a
least-squares line through the last 2 s of filtered scale readings:

- `slope_2s_g_s`, the flow;
- `inflight_g`, the line's negative intercept. A reading that lags the bottle by a total dead time *D* at flow *q*
  gives a line `m = q·(t − D)`, whose intercept is `−q·D`: exactly the mass still to arrive.

A linear model extrapolates that relation beyond the training range, so no delayed data was needed. Training ranges
are unchanged (actuator delay 0.04–0.12 s, sensor delay 0.05–0.15 s, noise 0.05–0.25 g). The tree models cannot
extrapolate and gain less. The model is registered as `ml-34a18f6caa1093830b035a3d` and is the default production
model and the model used by the 3D comparison. Inside the controller it uses the same 0–8 g bounds and fixed-weight
fallback as before.

## 3. Live anomaly detection

The station scores every scale sample while filling. Two learned parts form one score:

- a Minimum Covariance Determinant (robust covariance) model of how flow changes and detrended signal noise vary in
  normal fills; its robust Mahalanobis distance is divided by the alert distance learned on validation fills;
- the normal absolute-flow range learned from the same fills (7.9–16.6 g/s).

Two samples in a row at score 1.0 or more raise an alert in Production and in the AI Lab. The monitor only warns:
the rule-based faults still stop the pump. Two new injectable faults support the demonstration: **Partial clog**
(45% flow) and **Scale noise burst** (1.5 g extra noise). Results on held-out plants:

| Injected fault | Detected by AI | Median AI delay | Caught by existing rules |
| --- | ---: | ---: | ---: |
| Full blockage | 18/18 | 0.44 s | 15/18, median 2.40 s |
| Partial clog | 36/36 | 0.52 s | 0/36 |
| Scale noise burst | 18/18 | 0.24 s | 0/18 |
| Partial clog for the whole fill | 72/72 | 2.05 s (first 2 s window) | 0/72 |

No alert fired on 72 normal held-out fills or on the 40 nominal and flow-shift study fills. It flags 3 of 20 delayed
and noisy fills, whose 0.30 g sensor noise lies outside normal training. The likely cause is named correctly for 69
of 72 alerts.

## 4. Waste and cost

Overfilled product is given away; underfilled bottles (more than 1 g short) are rejected. Per 100,000 bottles on the
study seeds:

| Controller | Within ±1 g | Product given away | Underfilled rejects |
| --- | ---: | ---: | ---: |
| Timer | 48/60 | 32 kg | 20,000 |
| Fixed weight | 0/60 | 496 kg | 0 |
| Adaptive | 25/60 | 191 kg | 0 |
| Original ML | 40/60 | 102 kg | 0 |
| Physics-informed ML | 57/60 | 42 kg | 0 |
| RL agent | 40/60 | 149 kg | 0 |

The dashboard turns these into money with editable assumptions (default 2.00 USD/kg and 0.35 USD per reject).

## 5. Explainability

For every leaderboard model the report holds permutation importance on the held-out set: the increase in residual
error when one feature is shuffled. For the selected model the in-flight mass dominates (0.62 g), followed by the two
flow estimates. Production telemetry now carries the model's input vector, and the AI Lab shows a live breakdown of
the current pump-stop prediction: each feature's coefficient times its difference from the average training fill,
which is exact for a linear model.

## 6. Reinforcement learning

A tabular Q-learning agent learned when to stop the pump by trial and error over 6,000 simulated fills on training
plants. State: in-flight mass bin and remaining-gap bin. Actions: keep pumping or stop. Reward: minus the absolute
settled station-scale error (it never sees the evaluator's reference balance). Exploration follows a random stop gap
per episode, which Q-learning, being off-policy, still learns from. The greedy policy's error fell from 1.28 g to
0.33 g during training. In closed loop it keeps all 40 nominal and flow-shift fills within ±1 g but none of the
delayed and noisy fills: a lookup table cannot extrapolate to in-flight masses it never experienced. It is
registered as `ml-47dde6abeaf732e96c74a492` and can be selected in Production.

## Limits

All plants, faults and costs are simulated or assumed. The confirmation study covers the same three scenarios with
new seeds; it is not a hardware validation. The physics feature assumes a roughly constant flow over the last 2 s.
