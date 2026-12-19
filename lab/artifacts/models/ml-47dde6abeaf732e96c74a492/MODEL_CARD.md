# Reinforcement-learning stop policy card

SIMULATION — synthetic data. A tabular Q-learning agent learned when to stop the pump by trial and error in the simulator.

**Policy** Q-learning stop policy (reinforcement learning) (`ml-47dde6abeaf732e96c74a492`), artifact SHA-256 `47dde6abeaf732e96c74a492b114c9a152818acad3e95aaa761ae836630fb3c5`.

State: in-flight mass bin and remaining-gap bin. Actions: keep pumping or stop. Reward: minus the absolute settled
station-scale error. Episodes use plants drawn from the 84 training batches' ranges only. The learned policy is
stored as a stop margin per in-flight bin and runs through the same bounded, fallback-protected controller as the
regression models. See `artifacts/ai/report.json` for the learning curve and closed-loop results.
