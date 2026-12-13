# DAFT: Darwin Adjacent Fish Thieves

An open-source monitor of possible illegal foreign fishing in Australia's northern waters, from the Kimberley to the Torres Strait.

DAFT pulls satellite vessel detections from Global Fishing Watch, finds vessels that were not broadcasting their position ("dark-vessel candidates"), and checks them against every foreign fishing apprehension Border Force and AFMA have announced. It publishes a lagged public dashboard, drafts a monthly assessment for you to finish, and keeps a scored forecast ledger.

It doesn't try to out-detect Border Force. It's a public work sample: open data, a method fixed in advance (`docs/METHODS.md`), and a track record anyone can check.

## What's in the box

| Path | What it does |
| --- | --- |
| `daft/gfw.py` | Downloads radar (Sentinel-1) and optical (Sentinel-2) detections, AIS gaps, encounters, loitering and fishing effort, month by month, with caching, retries and a time budget |
| `daft/groundtruth.py` | Loads the curated apprehension record; scrapes AFMA/ABF releases into a review queue |
| `daft/gazetteer.py` | Turns place names in releases into coordinates, with a precision grade |
| `daft/boundaries.py` | Geoscience Australia maritime boundaries (MoU Box, EEZ) and the Natural Earth coastline |
| `daft/analysis.py` | Dark-vessel candidates, monthly baselines and anomaly flags, hotspots, the validation test |
| `daft/forecasts.py` | Append-only forecast ledger, Brier scores, calibration, base rates |
| `daft/report.py` | Drafts `reports/YYYY-MM/assessment.md` with evidence and a map; judgements left to you |
| `daft/dashboard.py` | Builds `docs/index.html`, the public dashboard (lagged 30 days) |
| `data/groundtruth/apprehensions_seed.csv` | 32 announced apprehensions (39 vessels), Sep 2025 to Nov 2026, each with its source release |
| `.github/workflows/daft.yml` | Weekly automatic update on GitHub Actions |
| `tests/` | 22 tests, including the whole fetch path against a fake API |

## Set it up (about 20 minutes)

1. **Get a Global Fishing Watch API token.** Create a free account at globalfishingwatch.org, open the API portal (globalfishingwatch.org/our-apis), request an access token, and accept the non-commercial terms.
2. **Create a GitHub repository** and push this folder to it.
3. **Add the token as a secret.** Repository Settings, then Secrets and variables, then Actions, then New repository secret. Name: `GFW_API_ACCESS_TOKEN`. Value: your token.
4. **Turn on GitHub Pages.** Settings, then Pages, then Deploy from a branch: `main`, folder `/docs`. The dashboard will live at `https://<you>.github.io/<repo>/`.
5. **Run it.** Actions tab, then "DAFT weekly update", then Run workflow. The first run backfills from September 2025 and can take more than an hour, so it stops after 60 minutes and the next run carries on from the cache. Run it a second time if the first stops early.

After that it runs itself every Tuesday morning, Brisbane time.

**Public or private repo?** The code and lagged outputs are safe to make public, and a public repo is a better portfolio piece. If you'd rather keep it private, GitHub Pages on a private repo needs GitHub Pro, which is free with the GitHub Student Developer Pack.

## Run it on your own machine

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
export GFW_API_ACCESS_TOKEN="your-token"
python -m pytest -q          # 22 tests
python -m daft run           # fetch, scrape, analyse, build dashboard, draft report
open docs/index.html
```

Locally you also get the full, unlagged data in `data/raw/` and `data/processed/` (`dark_candidates.csv.gz`, `monthly.csv`, `hotspots.csv`, `validation_events.csv`). That folder is git-ignored on purpose: it never goes public.

`python -m daft demo` runs everything on synthetic data, writing to `build/demo/`, so you can see the full dashboard and a report draft before your token arrives. Never publish demo output.

## Your weekly routine (30 to 60 minutes)

1. **Review new releases.** Open `data/groundtruth/scraped_candidates.csv`. For each real apprehension, check the release, de-duplicate it against existing events (the same seizure often appears in an ABF release and later an AFMA court release), and add a row to `apprehensions_reviewed.csv` using the same columns as the seed file. Border Force releases aren't listed anywhere scrapeable, so paste any you find into `data/groundtruth/urls_to_check.txt`.
2. **Log forecasts** for the coming month (see `docs/FORECASTING.md`), and resolve the ones that are due.
3. **Once a month, write the assessment.** The run drafts `reports/YYYY-MM/assessment.md` once a month is 30 days old. Write the bottom line, the key judgements, what changed and the indicators. That writing is the skill employers are hiring for, so it has to be yours.

## Ground rules (also in `docs/METHODS.md`)

- A detection is a **dark-vessel candidate**, never an "illegal vessel".
- Traditional Indonesian fishing in the MoU Box is legal; report it separately.
- Publish nothing newer than 30 days, nothing finer than 0.25 degree monthly cells, and nothing about patrol patterns.
- Name a vessel only if an official release did.
- Keep it non-commercial and credit Global Fishing Watch on every output.

## Known limits

- Announced apprehensions are a sample, not the full record (see METHODS).
- Sentinel-2 optical detections are called directly over HTTPS because the official Python client doesn't list that dataset yet. If GFW changes the endpoint, the run logs a warning and carries on with radar only.
- The boundary download link for AMB2020 may change. If MoU Box flags stay empty, download the Treaties and Seas and Submerged Lands Act datasets from data.gov.au into `data/boundaries/`.
- The Global Fishing Watch API allows one report at a time per token, so the pipeline is deliberately sequential.

## Credits and licences

- Satellite and AIS data: Powered by Global Fishing Watch, used under their non-commercial terms.
- Apprehensions: Australian Border Force and Australian Fisheries Management Authority media releases.
- Boundaries: Geoscience Australia, Australian Maritime Boundaries 2020.
- Coastline: Natural Earth (public domain).
- Code: MIT licence (see `LICENSE`).
