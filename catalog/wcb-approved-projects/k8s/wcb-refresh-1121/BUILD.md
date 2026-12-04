# wcb-approved-projects: refresh and land groups (#1121)

Refresh from CDFW BIOS ds672 (edition of 2026-09-30, 3,973 records), then derive the land
groups and the Almanac crosswalk from the new hex. A full rebuild: convert renumbers
`_cng_fid`, and the GeoParquet, PMTiles and hex are rebuilt together so they agree.

Apply in order, in `geo-workflows`:

1. `wcb-stage-raw.yaml`
2. `configmap.yaml` and `workflow.yaml` (generated: convert, plan, pmtiles, hex, repartition,
   checksums). After repartition, confirm no object under `hex/` predates the run.
3. The Almanac sites re-hex (#1116, `catalog/tpl/k8s/almanac-hex-1116`), so the crosswalk
   sees every Almanac site.
4. `../wcb-land-1121/wcb-land.yaml` with `UPLOAD=1` (its header has the commands).
5. `../wcb-stac-1121/wcb-publish-stac.yaml` (its header has the commands): edits the live
   collection through the guard, and uploads the Function default style (#1103), its
   thumbnail and the README. The README and style are drafted outside the repo and passed
   in the ConfigMap.
6. After `verify-stac.py --bucket public-tpl --dataset wcb-approved-projects` exits 0,
   `wcb-purge-raw.yaml`.

The convert source is `s3://…/ds672.gdb`: an `https://` .gdb fails to localize
(boettiger-lab/datasets#389).

Check (MCP): every flat `_cng_fid` is in the hex (expect 3,973), and every record is in
`land.parquet` exactly once.
