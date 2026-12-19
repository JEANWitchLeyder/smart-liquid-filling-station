# Liquid Filling Lab model card

SIMULATION — synthetic data. This model uses synthetic datasets exclusively.

**Selected predictor** Linear regression (`ml-9b1ebeee34ed958da3489d03`). Dataset configuration SHA-256 `4ca9ad5fdf699c0e150ba131a260dae62130ac9ac9679282899e9f9e722c56f7`. Inference artifact SHA-256 `9b1ebeee34ed958da3489d03cfa44bfd91d7e65b77a7160a550434119914ebc8`.

## Data and selection

The 120 independent development batches were split by batch into 84 training, 18 validation, and 18 predictor-test batches. The selected pipeline used 2382 usable residual labels across those splits. Each attempted example stopped at its sampled sensor threshold before measuring the settled label. Training excludes simulator truth, parameters, future observations, synthetic reference readings and scenario IDs. The separate closed-loop evaluation uses a distinct seed namespace.

The target label is settled **station sensor** net mass minus the reading at the pump-stop decision. Closed-loop accuracy is scored using a separate synthetic balance. The training domain includes flow factors 0.8–1.2, actuator delays 0.04–0.12 s, sensor delays 0.05–0.15 s, time constants 0.08–0.18 s and sensor noise SD 0.05–0.25 g. The delayed/noisy evaluation condition is outside those training delays and noise.

Choose simplest candidate within 0.05 g of minimum validation residual MAE. The candidate order is mean residual, linear regression, then forests ordered by shallower depth and larger minimum leaf.

| Validation candidate | Residual MAE (g) |
| --- | ---: |
| mean | 0.751836 |
| linear | 0.496321 |
| forest_4_10 | 0.496396 |
| forest_4_5 | 0.495184 |
| forest_8_10 | 0.493208 |
| forest_8_5 | 0.496794 |

Held-out predictor residual MAE was **0.412033 g** with signed prediction-minus-label bias **-0.162543 g** across 357 held-out labels. These scores characterize regression on simulated observations.

## Inference and limitations

Features in order are `measured_net_g, measured_slope_g_s, trailing_std_g, elapsed_fill_s, target_g`. Slope and population standard deviation use a trailing 0.5 s of filtered station data. Predictions are bounded to 0–8 g. Insufficient history, invalid values or prediction errors use the fixed threshold. Artifact loading checks SHA-256 and feature order and reads data-only JSON.

Seed `316207`. Fitting and inline inference-parity checks took 0.71 s with process peak RSS 82.6 MiB on the tested Mac. Library versions and dataset split identities are in the model metadata. No hardware validation, process certification or physical accuracy claims follow from the simulated scores.
