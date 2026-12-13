# DAFT methods

This file is the pre-registration for the project. The parameters below were fixed on 12 December 2026, before any satellite data was downloaded. Any later change gets a dated entry in the change log at the bottom, with the reason. Changing a threshold after seeing results, without saying so, would make the validation meaningless.

## Question

Can open satellite data show where foreign fishing vessels operate in Australia's northern waters, and how often does it pick up the vessels Border Force later apprehends?

## Areas

| Key | Area | West | South | East | North |
| --- | --- | --- | --- | --- | --- |
| `timor_kimberley` | Timor Sea, MoU Box and Kimberley | 118.5 | -18.0 | 129.0 | -10.5 |
| `arafura_nt` | Arafura Sea and NT coast | 129.0 | -14.5 | 138.5 | -8.8 |
| `torres_capeyork` | Torres Strait and Cape York | 141.0 | -11.6 | 144.2 | -9.0 |

## Data

| Source | Dataset | Used for |
| --- | --- | --- |
| Global Fishing Watch | `public-global-sar-presence:latest` (Sentinel-1 radar) | Vessels at sea, split into AIS-matched and unmatched |
| Global Fishing Watch | `public-global-sentinel2-presence:latest` (optical) | Small wooden and fibreglass boats that radar tends to miss |
| Global Fishing Watch | `public-global-gaps-events:latest`, `-encounters-events`, `-loitering-events` | Tracked vessels switching AIS off, meeting at sea, loitering |
| Global Fishing Watch | `public-global-fishing-effort:latest` | Context: tracked fleets' apparent fishing hours by flag |
| Australian Border Force, AFMA | Media releases | Ground truth: announced apprehensions |
| Geoscience Australia | Australian Maritime Boundaries 2020 | MoU Box and EEZ limit |
| Natural Earth | 1:50m land | Map coastline |

GFW data is used under its non-commercial terms, with attribution on every output.

## Definitions

- **Dark-vessel candidate:** a radar or optical detection that GFW did not match to any AIS-broadcasting vessel. It is a lead, never a claim of illegal activity.
- **Announced apprehension:** an interception described in an ABF or AFMA release, dated to the interception (not the court date), placed at the named feature.
- **Location precision:** `named` (cited gazetteer, about 2 km), `approx` (charts, about 15 km), `region` (sea centroid, excluded from validation).

## Validation test (fixed)

An announced apprehension counts as a **hit** if at least one dark-vessel candidate lies within **50 km** of its location in the **7 days up to and including** the apprehension date.

- Only `named` and `approx` locations are tested.
- Only apprehensions whose 7-day window lies inside the satellite data range are tested.
- **Chance rate:** the same test repeated with every apprehension date shifted by -90, -60, -45, +45, +60 and +90 days, averaged. This asks how often a candidate happens to be nearby anyway.
- **Lift** = hit rate / chance rate. Above 1 means candidates cluster before real apprehensions more than at random times.

Report the hit rate, chance rate, lift and the number of events, including the misses. With 30-odd events a year, treat any result as indicative, not conclusive.

## Monthly baseline

For each region and month, the expected candidate count is the mean of the previous 12 months that have data (at least 3 needed). A month is **unusually high** when the Poisson probability of a count at least that large is below 0.05. Coverage (days with imagery) is reported beside every count, because a low count in a month with little imagery is a data gap, not a quiet sea.

## Publication rules

1. Nothing newer than 30 days is published (`PUBLICATION_LAG_DAYS`).
2. Satellite candidates are published only as monthly counts on a 0.25 degree grid.
3. No vessel is named unless an official release named it.
4. Nothing about enforcement patrol patterns is published.
5. Traditional fishing in the MoU Box is legal; detections there are reported separately and never called illegal.
6. Raw and processed satellite data stay out of the public repository.
7. The pipeline drafts evidence; the analyst writes every judgement.

## Known limitations

- Announced apprehensions are a sample. The ABF reported 23 interceptions off northern Queensland and the Torres Strait by 21 May 2026; public releases describe 11 vessels there in that period.
- Some releases give only a sea or region; those events are mapped but not validated.
- Radar misses many small non-metal hulls; optical imagery fails under cloud, which is heavy in the wet season.
- GFW events are algorithmic estimates of apparent behaviour.
- Gazetteer points marked `approx` were placed from charts and could be 15 km out.

## Change log

| Date | Change | Reason |
| --- | --- | --- |
| 2026-12-12 | Initial registration | |
