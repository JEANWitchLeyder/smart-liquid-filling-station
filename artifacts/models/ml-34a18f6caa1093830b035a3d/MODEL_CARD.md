# Physics-informed residual model card

SIMULATION — synthetic data. This model uses synthetic datasets exclusively.

**Predictor** Linear regression · Physics-informed 7 features (`ml-34a18f6caa1093830b035a3d`), artifact SHA-256 `34a18f6caa1093830b035a3daa00e3384c3758011a4df24cd3620a6323574f8b`.

It is trained on the same 120 development batches, split and seeds as the original model. Two features are added
to the original five: the flow from a least-squares line through the last 2 s of filtered scale readings, and the
negative intercept of that line. The intercept is the mass that is already delivered or still in flight, because a
delayed scale reading lags the bottle by flow x total dead time. Training covers only the original ranges
(actuator delay 0.04-0.12 s, sensor delay 0.05-0.15 s, noise 0.05-0.25 g).

Validation residual MAE **0.2103 g**; held-out residual MAE
**0.2004 g** over 357 labels. See `artifacts/ai/report.json` for the
closed-loop results, including the delayed and noisy stress scenario that lies outside the training ranges.
Predictions are bounded to 0-8 g; missing history, invalid values or inference errors use the fixed threshold.
