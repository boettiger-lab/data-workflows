# conservation-almanac-2024-sites: re-hex with overlap polyfill (#1116)

The hex asset left out 14,237 of 67,428 sites: each is a compact polygon too small for any
res-10 cell centre to fall inside it (all under 12 acres; none has an invalid geometry).
Overlap polyfill gives every site at least one cell and adds `cover_frac`.

Hex only. The GeoParquet and PMTiles are unchanged, so `_cng_fid` keeps its numbering. The
generated `workflow.yaml` would re-convert the GeoParquet in place and rebuild the PMTiles, so
it and the convert, PMTiles and setup-bucket jobs are left out. Their step-by-step parts run
in `geo-workflows`:

1. `conservation-almanac-2024-sites-plan.yaml`; read `chunks=N` from its pod's termination message.
2. `conservation-almanac-2024-sites-hex.yaml`, patched to `completions: N`,
   `parallelism: min(N, 50)` (the orchestrator's own patch):
   `kubectl patch --local -f <hex.yaml> --type merge -p '{"spec":{"completions":N,"parallelism":P}}' -o yaml | kubectl apply -n geo-workflows -f -`
3. `conservation-almanac-2024-sites-repartition.yaml`.
4. `conservation-almanac-2024-sites-checksums.yaml`.
5. `almanac-publish-stac.yaml` (with `set_stac.py`): edits the live collection through the
   guard (hex `created`, `cover_frac`, and the description's hex coverage sentence).

Check (MCP): `COUNT(DISTINCT tpl_id)` on the hex is 67,428, and no object under `hex/`
predates the run.
