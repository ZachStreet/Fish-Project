# Forecasting guide

The forecast ledger is the part of DAFT nobody can fake: dated probabilities, written before the outcome, scored in public. These are your forecasts, so the pipeline never writes one for you.

## Rules

1. Log a forecast before the period it covers starts.
2. Never edit one. If your view changes, log a new forecast with a new id.
3. Every question must resolve from a public source, with no judgement call.
4. Resolve everything, including the ones you got wrong.

```bash
python -m daft forecast add \
  --question "Will ABF or AFMA announce 2 or more foreign fishing vessel apprehensions in the Arafura Sea and NT coast region with interception dates in March 2027?" \
  --probability 0.35 \
  --resolve-by 2027-04-30 \
  --criteria "Count vessels in ABF/AFMA releases published by 30 Apr 2027 with interception dates 1-31 Mar 2027 inside the arafura_nt box."

python -m daft forecast resolve --id F2027-001 --outcome no
python -m daft forecast score
python -m daft forecast base-rates
```

Allow about a month after the period for releases to appear, because court releases often come weeks after the interception.

## Base rates to start from

Announced apprehended vessels per month, September 2025 to November 2026 (15 months), from the seed record. Recompute any time with `forecast base-rates`.

| Region | Mean vessels per month | Share of months with any | Most in one month |
| --- | --- | --- | --- |
| Arafura Sea and NT coast | 1.00 | 47% | 4 |
| Torres Strait and Cape York | 0.87 | 40% | 4 |
| Timor Sea, MoU Box and Kimberley | 0.73 | 40% | 3 |

Start from the base rate, then adjust for what you know: season, weather, recent satellite activity, new operations. Write the reason in `--notes`, so you can learn from the misses later.

## Question templates

- **Any activity:** Will ABF/AFMA announce at least one apprehension in region R with an interception date in month M?
- **Volume:** Will announced apprehensions across all three regions in quarter Q total N or more vessels?
- **Satellite:** Will dark-vessel candidates in region R in month M exceed the 12-month baseline (the dashboard's "unusually high" flag)?
- **Escalation:** Will a release in month M describe a vessel carrying more than 5 tonnes of catch?
- **Policy:** Will China extend its suspension of the October 2025 rare earth export controls beyond 10 January 2027? (Useful practice outside the fishing data.)

## Reading your score

The Brier score is the average of (probability - outcome) squared. 0 is perfect; always answering 50% scores 0.25. Calibration matters as much as the score: of the times you said 70%, about 70% should have happened. `forecast score` prints a calibration table once you have enough resolved questions.
