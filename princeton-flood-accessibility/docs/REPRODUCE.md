# Reproduce the Princeton flood website

Mckenna Crocker and Annie Huettel.

The live page is [https://a44e9e75f7d942de.flypod.page/](https://a44e9e75f7d942de.flypod.page/).

This file is the reproducibility package. A clone of this branch already contains the inputs, the scripts, and the website. The commands below rebuild that website from those files. They do not invent a depth, a traffic volume, or an emissions factor.

Run every command from `princeton-flood-accessibility/`. Python is 3.11 or newer. The packages are `requirements.txt`.

```bash
cd princeton-flood-accessibility
pip install -r requirements.txt
```

## What a clone already contains

These inputs are committed. No script has to download them before the first run.

| File | What it is |
| --- | --- |
| `data/raw/princeton_boundary.geojson` | NJGIN municipal boundary of Princeton, the course snapshot copied unchanged on 2026-11-02. Provenance is `data/raw/boundary_provenance.json`. No script downloads this file. |
| `data/raw/usgs_3dep_princeton_10m.tif` | USGS 3DEP bare-earth clip, about 10 m, EPSG:26918. Not a flood grid. |
| `data/raw/nhd_princeton_channels.geojson` | NHD flowlines and Carnegie Lake used as the channel reference. |
| `data/raw/njdot_aadt_princeton_2024.csv` | NJDOT 2024 AADT station rows for Mercer County communities whose name contains Princeton. |
| `data/raw/usgs_ida_nj_high_water_marks_2021.csv` | USGS Hurricane Ida high-water marks for New Jersey, 139 rows. |
| `data/raw/nbi_nj_2025_delimited.txt` | FHWA 2025 New Jersey National Bridge Inventory. No script in this repository downloads it. |
| `data/raw/osm_destinations_princeton.geojson` | OSM hospital, school, fire, police, town hall, and ambulance points. |
| `data/raw/njogis_princeton_centerlines.gpkg` | NJOGIS centerlines that meet Princeton. The page does not use this file as the routable graph. |
| `data/processed/princeton_drive_network.graphml` | Saved drive graph, EPSG:3424. |
| `data/processed/princeton_accessibility.geojson` | Saved closure status and depths for every rise. |
| `web/index.html`, `web/app.js`, `web/styles.css` | The page. No script writes `index.html`. |
| `web/data/` | The JSON and GeoJSON the page fetches. |

The processed network, exposure, accessibility, FEMA, bridge-deck, ENSO, and Ida-comparison files listed in `README.md` are committed as well.

## The one gitignored download

`princeton-flood-accessibility/.gitignore` ignores only `data/raw/osmnx_cache/`. That folder is the OSMnx Overpass cache. It is not a finished network, and a clone does not have it.

`python3 scripts/download_roads.py` creates `data/raw/osmnx_cache/` and rewrites the network files. Re-running it calls the Overpass API, so the network can differ from the committed extract. The committed extract is the one retrieved 2026-11-02T21:58:38Z.

If one of the committed raw files above is missing, the command that writes it is in the last section. Do not delete `data/raw/princeton_boundary.geojson` or `data/raw/nbi_nj_2025_delimited.txt`. Nothing in this repository downloads those two files.

## 1. Princeton boundary and the drivable network

`python3 scripts/download_roads.py` reads `data/raw/princeton_boundary.geojson` and downloads the OpenStreetMap drive network with OSMnx `network_type="drive"`, `simplify=true`, `retain_all=true`, and `truncate_by_edge=true`. The filter keeps public streets a motor vehicle can use. It does not drop bridges.

`src/network/tags.py` stores each way’s `highway` tag as `road_class`: `motorway_trunk`, `primary`, `secondary`, `tertiary`, `residential` (also `unclassified` and `living_street`), `service`, or `other`. An OSM `bridge` tag other than `no`, `false`, `0`, or `none` sets `is_bridge` on the whole centerline. That flag is not a deck elevation. `layer` greater than 0 is stored as `is_positive_layer` and is not treated as a bridge.

The saved network is EPSG:3424: 932 nodes, 2,442 directed edges, 1,298 centerlines, 232,984.8 m inside the municipality, and 20 bridge-tagged centerlines. A two-way street is two directed edges and one centerline.

## 2. USGS 3DEP channel-relative rises

`python3 scripts/flood_exposure.py` reads the saved centerlines, the 3DEP clip, and the NHD channels. It refuses to run unless `config/settings.yaml` marks the scenario as not a Hurricane Ida simulation.

Depth at a sample is `max(0, channel DEM + stage − road DEM)`. The channel cell must be within 500 m and at most 2.0 m above the road. Samples are about 10 m apart. The rises in `scenario.stage_above_channel_dem_m` are 0, 0.25, 0.50, 0.75, 1.00, 1.25, 1.50, 1.75, and 2.00 m. Each rise is its own computation. The script does not interpolate between them, and they are not a forecast.

If `data/raw/usgs_3dep_princeton_10m.tif` is missing, this script downloads it once from the USGS 3DEP ImageServer and writes `data/raw/usgs_3dep_princeton_10m.provenance.json`. If `data/raw/nhd_princeton_channels.geojson` is missing, this script downloads it once. An existing raw file is not overwritten.

Bridge-tagged centerlines are left unmatched. The ground under the span is not sampled.

## 3. Closure rule, passenger cars, and bridge decks

`python3 scripts/accessibility.py` reads the saved exposure and the saved graph. It does not recompute a depth and it does not interpolate a rise.

A centerline is assumed closed only when at least half of `length_m_inside` is pieces at or above 0.30 m. The fraction is `accessibility.closure_piece_fraction: 0.50` in `config/settings.yaml`. The 0.10 m and 0.30 m cuts are preliminary assumptions, not an NJDOT, FEMA, or Princeton closure standard. A deep sample on less than half the centerline does not close it. Bridge decks and centerlines with no channel match stay in the graph.

The page uses these two sentences, and no others, for a passenger car. They are in `web/app.js`.

- Not assumed closed: “A passenger car can still pass.”
- Assumed closed: “Do not drive a passenger car. Half the centerline is at or above 0.30 m.”

`python3 scripts/bridge_decks.py` joins the committed National Bridge Inventory file to the 20 bridge centerlines. That file has no deck-elevation column. The saved join has `n_with_deck_elevation: 0` and `n_sampled: 0`. Terrain under a bridge is not used as a deck. Accessibility is not rerun by this script.

## 4. Routing on roads that remain open

`scripts/export_static_site.py` calls `src/dashboard/routing.py`, which reads `data/processed/princeton_drive_network.graphml` and `data/processed/princeton_accessibility.geojson` and writes `web/data/routing.json`. An edge is marked closed at a rise only when that rise already has `routing_status` `assumed_closed`.

On the page, `shortestOpenPath` in `web/app.js` is a shortest path on those saved edges. Edges marked closed at the chosen rise are left out. The length is the saved edge length. The turn list uses only road names already stored on that path. The page does not route on an affected centerline and does not recompute a depth.

## 5. Generate the page and open it

`web/index.html` is the page source. No script generates it.

`python3 scripts/export_static_site.py` rewrites the files the page fetches, from the saved results. It does not recompute a depth, interpolate a rise, scale a depth by ENSO, or sample a bridge deck. It writes `web/data/summary.json`, `roads.geojson`, `boundary.geojson`, `enso.json`, `ida.json`, `bridge-decks.json`, `fema.json`, `fema-zones.geojson`, `observed-reports.geojson`, `name-check.json`, and `routing.json`.

`python3 scripts/export_ida_hwm.py` reads `data/raw/usgs_ida_nj_high_water_marks_2021.csv` and writes `web/data/ida-hwm.geojson`. It copies the published points. It does not join a mark to a road.

`python3 scripts/dashboard.py` serves `web/index.html` at [http://127.0.0.1:8765/](http://127.0.0.1:8765/). The page loads the files in `web/data/`. Stop the server with Ctrl-C.

The full sequence, from this directory, is:

```bash
pip install -r requirements.txt
python3 scripts/fetch_njdot_aadt.py
python3 scripts/fetch_usgs_ida_hwm.py
python3 scripts/download_roads.py
python3 scripts/flood_exposure.py
python3 scripts/accessibility.py
python3 scripts/update_enso.py
python3 scripts/validate_ida.py
python3 scripts/bridge_decks.py
python3 scripts/fema_overlay.py
python3 scripts/njogis_roads.py
python3 scripts/export_static_site.py
python3 scripts/export_ida_hwm.py
python3 scripts/dashboard.py
```

`fetch_njdot_aadt.py` rewrites the committed AADT extract from the NJDOT 2024 table. `fetch_usgs_ida_hwm.py` rewrites the committed high-water-mark CSV from the USGS ScienceBase file, DOI 10.5066/P9IWCH6T. `update_enso.py` refreshes `data/processed/enso_latest.json` from NOAA. If NOAA is unreachable and that file already exists, the saved observation stays. `validate_ida.py` writes a qualitative comparison. It does not score the scenario and does not assign an Ida depth. `fema_overlay.py` queries the National Flood Hazard Layer and does not rewrite a scenario depth. `njogis_roads.py` reuses `data/raw/njogis_princeton_centerlines.gpkg` when that file exists and does not overwrite it. The comparison does not replace the routable graph.

`python3 -m pytest` checks the saved files. It fails if the network, the exposure, or the accessibility output has not been written.

## 6. What the page is not

The banner in `web/index.html` says: “Each mark is a chosen rise already computed, not Hurricane Ida's flood and not a forecast.”

- The rises are the labeled 3DEP scenario. `hurricane_ida_depth` stays false. No Ida depth is assigned to a Princeton road.
- The nine marks are not interpolated and are not a forecast.
- El Niño and La Niña are climate context only. The page says they do not change the rise or which roads close. `enso_scales_depths` stays false.
- No published Princeton rainfall-change factor is in this repository. The page says: “The rainfall increase is not estimated.” The NJDEP record in `src/geospatial/flood_catalog.py` is a Blue Acres mention of a Manville Borough Ida depth grid. No raster from that page was found, it was not sampled, and it is not a Princeton road depth.
- NJDOT AADT values are not copied onto centerlines. `accessibility.py` snaps each station record to the nearest centerline and records whether that centerline is assumed closed. `aadt_summed` is false. The values are not a count of travelers.
- The 139 USGS Ida high-water marks are outside Princeton. The saved count inside the municipal boundary is 0. The nearest is 2,269.7 m outside. The map layer says: “Surveyed high-water marks outside Princeton, not Ida's flood on Princeton roads.” A click shows the published height above ground when that field is present. That height is not a road depth.

The five Pennsylvania Ida depth grids are not in this repository and are not used. `python3 scripts/check_raster_coverage.py /path/to/chaddsford_depth_grid.tif` only repeats the header check on a local GeoTIFF you already have. The script does not download a raster and does not sample a Princeton depth. The committed inspection is `data/processed/ida_raster_coverage_check.json`.

## If a committed raw file is missing

| Missing file | Command that writes it |
| --- | --- |
| `data/raw/osmnx_cache/` | `python3 scripts/download_roads.py` |
| `data/raw/usgs_3dep_princeton_10m.tif` | `python3 scripts/flood_exposure.py` (only when the file is absent) |
| `data/raw/nhd_princeton_channels.geojson` | `python3 scripts/flood_exposure.py` (only when the file is absent) |
| `data/raw/osm_destinations_princeton.geojson` | `python3 scripts/accessibility.py` (only when the file is absent) |
| `data/raw/njdot_aadt_princeton_2024.csv` | `python3 scripts/fetch_njdot_aadt.py` |
| `data/raw/usgs_ida_nj_high_water_marks_2021.csv` | `python3 scripts/fetch_usgs_ida_hwm.py` |
| `data/raw/njogis_princeton_centerlines.gpkg` | `python3 scripts/njogis_roads.py` (only when the file is absent) |

`data/raw/princeton_boundary.geojson` and `data/raw/nbi_nj_2025_delimited.txt` are committed, and no script downloads them.

## Notes already in this repository

`README.md` is the project overview and the same command list. `docs/municipal-briefing.md` is the municipal briefing. `docs/demo-script.md` is the one-page walkthrough. Those two notes describe the earlier page that switched between +1.0 m and +2.0 m. The current page uses every saved rise from 0 m to 2.0 m. Numbered stage writeups are not in this repository.
