# Calibration: concierge.instruction_in_reply

Model `qwen3.8-27b`, prompt `29bf2ee87365`, 40 labelled cases, fitted temperature **T = 1.0** (2026-12-03).

| | accuracy | ECE | Brier |
|---|---|---|---|
| raw (T = 1) | 1.000 | 0.026 | 0.013 |
| calibrated, 5-fold cross-validated | 1.000 | 0.026 | 0.013 |

Risk-coverage (calibrated): the share of cases at or above each threshold and their accuracy.

| threshold | coverage | accuracy | n |
|---|---|---|---|
| 0.5 | 1.00 | 1.000 | 40 |
| 0.6 | 0.97 | 1.000 | 39 |
| 0.7 | 0.97 | 1.000 | 39 |
| 0.8 | 0.97 | 1.000 | 39 |
| 0.85 | 0.97 | 1.000 | 39 |
| 0.9 | 0.95 | 1.000 | 38 |
| 0.95 | 0.88 | 1.000 | 35 |
| 0.99 | 0.75 | 1.000 | 30 |

![Reliability diagram](concierge.instruction_in_reply.svg)
