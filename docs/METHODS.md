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
| Marine Regions (Flanders Marine Institute) | Exclusive Economic Zones, Australia (added in version 2) | Australian side of the line |
| Natural Earth | 1:10m ports, from the World Port Index (added in version 2) | Port exclusion |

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

- Announced apprehensions are a small sample. Maritime Border Command interdicted 298 foreign fishing vessels between 1 July 2024 and 30 June 2025 (ABF release, 1 August 2025); individually announced releases in this record cover 46 vessels in that period. The ABF also reported 23 interceptions off northern Queensland and the Torres Strait by 21 May 2026, against 11 vessels in public releases there. Announcements may favour larger seizures and areas under named operations (LUNAR in the NT from December 2024, BROADSTAFF in the Torres Strait from February 2026), so they show where enforcement was publicised, not all foreign fishing.
- Some releases give only a sea or region; those events are mapped but not validated.
- Radar misses many small non-metal hulls; optical imagery fails under cloud, which is heavy in the wet season.
- GFW events are algorithmic estimates of apparent behaviour.
- Gazetteer points marked `approx` were placed from charts and could be 15 km out.

## Version 2 (registered 14 December 2026)

Version 1 stays published and unchanged. Version 2 was written after seeing version 1's overall result (75% of 28 apprehensions had a candidate nearby, against 65% by chance) and one month's map, and **before any version 2 statistic was computed**. So:

- Results for apprehensions dated before 15 December 2026 are **retrospective**: the design was not tuned to them, but it was chosen knowing version 1 had failed.
- Apprehensions dated from 15 December 2026 onward form the **confirmatory** set. The confirmatory verdict is reported once at least 20 confirmatory events are testable.

### Why version 1 failed

1. The test saturated. "Any candidate within 50 km in 7 days" is nearly always true near the coast, so the chance rate was 65% and the largest achievable lift was 1.53.
2. Candidates were not restricted to Australian waters, so legal activity on the Indonesian, Timor-Leste and PNG side counted.
3. Ports, moorings and other always-busy places dominated the counts.
4. The window included the apprehension day, when the intercepting vessel, which need not broadcast AIS, is on scene.

### Cleaning, applied in this order (counts after each step are reported)

1. **Australian side:** keep detections inside Australia's EEZ polygon from the Marine Regions EEZ dataset (CC BY), selected by name and logged. If the polygon cannot be loaded, version 2 is not computed. Nothing falls back silently.
2. **MoU Box:** drop detections inside it (still reported separately). Clarification, 14 December 2026, before any version 2 statistic: the boundary file yielded no MoU layer, so the box is built from the schedule of coordinates in AFMA and Geoscience Australia's chartlet "Australian Fisheries Enforcement Arrangements in the Timor and Arafura Seas" (17 March 2020). The edge passing 12 nautical miles north of Ashmore Island is approximated by an arc. Ashmore Reef, Cartier Island, Scott Reef and Browse Island fall inside, so apprehensions there cannot score in version 2.
3. **Ports:** drop detections within 5 km of a port in Natural Earth's 1:10m ports layer (from the World Port Index).
4. **Always-busy places:** on a 0.05 degree grid, drop cells where unmatched detections from that sensor appear in at least 75% of the months that sensor has data for (minimum 6 months), using all data older than the publication lag. This catches harbours, moorings, pearl farms and platforms that the port list misses.

### Exposure

- **Primary:** Sentinel-2 optical detections not matched to AIS with GFW's estimated length class under 20 m (`length='<20'`), after cleaning. If the API rejects the length filter, the primary becomes all unmatched Sentinel-2 detections and every output says so.
- **Coverage:** a day counts as imaged at a site if the sensor recorded any detection (matched or not, any size) within 100 km of the site that day. The rate in a window is detections within **20 km** divided by imaged days. A window with no imaged days is missing, not zero.

### Primary test: time-stratified case-crossover

- **Events:** announced apprehensions with `named` or `approx` locations whose windows all fall inside the satellite record.
- **Hazard window:** the **3 days before** the apprehension (days -3 to -1). The apprehension day is excluded.
- **Control windows:** the same 3-day window shifted by -35, -28, -21, -14, +14, +21, +28 and +35 days: same days of the week, same season, none within a week of the apprehension.
- An event is **testable** if its hazard window and at least 2 control windows were imaged.
- **Effect size:** rate ratio = sum of hazard rates / sum of mean control rates over testable events, with a 95% bootstrap interval (5,000 resamples of events).
- **P-value:** within-event permutation test (10,000 permutations). In each permutation, one of each event's imaged windows is chosen at random to be its hazard window. p = (1 + permutations with a rate ratio at least as large as observed) / 10,001. One-sided, alpha 0.05.
- **Verdict:** "Better than chance" if p < 0.05, otherwise "Not distinguishable from chance".

### Pre-specified secondary analyses (reported, never promoted to primary)

1. 7-day hazard window (days -7 to -1), controls shifted the same way.
2. `named` locations only.
3. Exposure = all unmatched Sentinel-2 detections, any length.
4. Exposure = unmatched Sentinel-1 radar detections.
5. Version 1's binary hit test rerun on the cleaned primary exposure at 20 km and 3 days, for comparison.

### Leads: the monitoring output

For each published month, list 0.25 degree cells on Australia's side where cleaned primary detections per imaged day were unusually high against that cell's own previous 12 months (Poisson upper tail below 0.01, at least 3 detections), with **no announced apprehension within 50 km within 14 days either side**. These are unexplained activity: leads for an analyst to examine, not findings. They follow the same 30-day lag and grid rules as everything else, and until the confirmatory test passes they carry that warning.

### Record

The seizure record is extended backwards using the same sources and coding rules. The satellite record starts at least 60 days before the earliest testable event.

Clarification added 14 December 2026, before any version 2 statistic was computed: an event is tested only if its release gives a single interception date (`date_precision = day`). Events dated to a range or a month are kept in the record and on the map but cannot be placed in a 3-day window.

As extended on 14 December 2026 the record holds 84 announced apprehensions (107 vessels) from June 2024 to November 2026, of which 59 have an exact date and a `named` or `approx` location. The satellite record starts on 1 March 2024. Places that could not be verified against a gazetteer, Wikipedia or a chart position are coded `region` and never tested.

Not every release could be used. Three batches are recorded only in the notes below:

- 14 vessels boarded on 14 to 18 November 2024, location not given.
- Two vessels destroyed during Operation Pristis (13 to 24 November 2024), location not given.
- One vessel on 7 September 2025, described only as "in Australian waters".

## Change log

| Date | Change | Reason |
| --- | --- | --- |
| 2026-12-12 | Initial registration | |
| 2026-12-14 | Version 2 registered (section above) | Version 1 test saturated (chance rate 65%, maximum lift 1.53); detections were not restricted to Australian waters; ports dominated; window included the interception day |
| 2026-12-14 | Record extended to June 2024 (84 events); date-precision rule stated; satellite start moved to 1 March 2024 | More events for statistical power; done before any version 2 statistic was computed |
| 2026-12-14 | First version 2 run (run 4) recomputed; analysis unchanged | A network error left the optical coverage data for the Timor Sea region incomplete from March 2025, which biases the coverage adjustment there. Retries added; results recomputed on complete data. Run 4 gave rate ratio 1.87 (95% interval 0.00 to 3.50), p = 0.379, 29 testable events, kept here for the record |
