# wcb-approved-projects: refresh and land groups (#1121)

Refresh from CDFW BIOS ds672 (edition of 2026-09-30, 3,973 records), then derive the land
groups and the Almanac crosswalk from the new hex. A full rebuild: convert renumbers
`_cng_fid`, and the GeoParquet, PMTiles and hex are rebuilt together so they agree.

Apply in order, in `geo-workflows`:

1. `wcb-stage-raw.yaml`
2. `configmap.yaml` and `workflow.yaml` (generated: convert, plan, pmtiles, hex, repartition,
   checksums). After repartition, confirm no object under `hex/` predates the run.
3. `../wcb-land-1121/wcb-land.yaml` with `UPLOAD=1` (its header has the commands).
4. the STAC publish job, then remove `raw/wcb-approved-projects/`.

Check (MCP): every flat `_cng_fid` is in the hex (expect 3,973), and every record is in
`land.parquet` exactly once.
