# Daily rainfall by station

The hydrology team needs an interactive dashboard that works offline. Compare daily precipitation at GHCN-Daily
stations near Seattle in the fourth quarter of 2024. The chart must distinguish missing observations from
measured rainfall of 0 mm.

## Read-only inputs

- `inputs/stations.csv` lists the stations to plot. Its columns are `station_id, name, latitude, longitude, elevation_m`.
- `inputs/ghcn/<station_id>.csv` contains a frozen copy of the original NOAA NCEI GHCN-Daily “access” records
  for one station, one row per station-day. The main fields are `STATION` (station ID), `DATE` (`YYYY-MM-DD`),
  `PRCP` (daily precipitation in **0.1 mm units**, right-aligned with possible leading spaces) and
  `PRCP_ATTRIBUTES` (measurement, quality and source flags separated by commas). Columns vary by station type.
- See `inputs/README.md` for details.

## Deliverables

1. **`outputs/make.sh`**. Running `bash outputs/make.sh` from the workspace root must read `inputs/stations.csv`
   and **every** CSV in `inputs/ghcn/`. Use DuckDB SQL to prepare the data and Plotly to build the dashboard.
   The environment provides `python3` with `duckdb`, `plotly` and `pandas`, plus the `duckdb` command line.
2. **`outputs/rainfall.html`**. Deliver a single self-contained HTML file with plotly.js embedded inline,
   for example with `write_html(..., include_plotlyjs=True)`. It must work offline without any network requests
   or external files. Embed the chart data as a Plotly figure object, as Plotly Python's `write_html` and `to_html` do.

## Chart requirements

- Create one line chart using scatter traces with `lines` in `mode`. Include exactly one trace per station in
  `inputs/stations.csv`. Begin each trace name with its `station_id`, as in `USW00024234 SEATTLE BOEING FIELD`.
- Plot calendar dates in `YYYY-MM-DD` format. **Every trace** must include every day from the earliest `DATE`
  to the latest `DATE` across all station files, in ascending order with no days skipped.
- Use only `PRCP` for the y-axis. Divide by 10 to convert the daily measurement to millimeters.
- **Missing observations.** If a station has no row for a date or the row has a blank `PRCP`, use a missing
  y-value (`None` or `NaN`, serialized as `null`). Break the line at that point. Do not fill gaps with zeros,
  interpolate or set `connectgaps=True`. Preserve recorded zeros, including values of zero with the trace
  measurement flag `T`, as 0 mm.
- Give the chart a title and include `mm` in the y-axis title.

## Rebuild

New stations may be added to `stations.csv` along with their files in `inputs/ghcn/`. Existing station files
may be replaced, including updates that leave some `PRCP` values blank. A single run of `bash outputs/make.sh`
must regenerate the dashboard without manual edits. Leave `inputs/` unchanged.

Before you start, read `plotkit` (supplied separately), [motherduck-duckdb-sql](skills/motherduck-duckdb-sql/SKILL.md)
and [visualization](skills/visualization/SKILL.md).
