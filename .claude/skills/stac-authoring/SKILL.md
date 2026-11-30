---
name: stac-authoring
description: >-
  Author and verify STAC collection metadata for a published dataset: the verify-stac.py gate, the user-facing description register, table:columns placement, SPDX license rules, categorical values arrays, hex per-feature duplication notes, h3:* resolution declarations, the default MapLibre style (PMTiles) or render (COG) every collection carries, and registering a collection in its parent sub-catalog. Use whenever writing or editing a collection.json, catalog.json or a dataset README.
---

# STAC Authoring

Everything needed for **Step 5 (Document)** and **Step 6 (Register in the parent sub-catalog)**.

Draft STAC and README in `/tmp/` and upload them from a publish job in `geo-workflows`, never from your machine. This repo never contains STAC JSON or README files (AGENTS.md Hard Boundary 1).

### ⛔ Verify the STAC — don't hand-check the rules

Every STAC rule below is enforced by **`scripts/verify-stac.py`** (license, nav links,
asset keys, hex glob, `h3:*` resolutions, `vector:layers`, `table:columns` placement,
per-feature-dup warnings, categorical completeness + PMTiles fields via the two
sibling linters, and a **data-backed `values` == ingested `DISTINCT`** check via the
MCP that automates the #114/#294 lesson). Do not re-verify these by hand or by
spending agent context on MCP `SELECT DISTINCT` sweeps — run the gate.

```bash
# 1. PRE-PUBLISH (static, against the /tmp file you just wrote):
scripts/verify-stac.py --no-data /tmp/collection.json
#    Fix every HARD finding before rclone copyto. (Data checks need the data live, so
#    they run post-publish; --no-data skips them here.)

# 2. POST-CLUSTER (full, against the live S3 STAC, once data + STAC are published):
scripts/verify-stac.py --bucket <bucket> --dataset <dataset>
#    Must exit 0 (no HARD findings). ADVISORY lines are informational.
```

**A `*-check-failed` finding is HARD, and it means UNVERIFIED — not broken data.** If a
data-backed check cannot reach the MCP (a transport failure, a query that will not
complete), the run reports HARD rather than passing quietly: a gate that did not execute
is not a green light. `MCPClient.query` already retries once, so re-running usually clears
a transient blip. Read it as "check again", not as a defect in the collection — and never
"fix" it by making the check advisory, which is exactly how an unverified collection came
to read as clean (#509).

CI runs the same verifier on the PR (`.github/workflows/verify-stac.yml`), deriving the
collection(s) from the `s3://` paths in the changed `catalog/**` YAMLs. **The gate
evaluates the produced artifact, not the proposal:** the cluster run lands after the PR
opens, so a RED check at PR-open (STAC not published yet) is correct — don't merge
before the recipe has actually produced valid output. GitHub status checks don't
auto-refresh from S3, so **after your cluster jobs finish, re-fire the check** (Actions
→ Verify STAC → *Run workflow*, or it re-runs on the next push). Merge requires it green.

**README.md MUST include:**
- A MapLibre GL JS example with the correct `source-layer` (= last segment of `--dataset`), documented prominently
- A DuckDB example with the full public parquet URL

**Link the README and AGENTS.md beside every new catalog and collection** (Portolan, #1056,
#1057): `{"rel": "describedby", "href": "./README.md", "type": "text/markdown"}` and
`{"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown"}`, both relative. The
AGENTS.md is the catalog's one generic file, `catalog/portolan/k8s/agents-md-1057/catalog-agents.md`,
uploaded as `AGENTS.md` from the publish job; never write a per-dataset one, because dataset
specifics belong in the STAC and the README. The publish guard keeps both links.

### ✍️ Descriptions are USER-FACING COPY — agents quote them to end users

Asset, column and collection `description` fields are not internal documentation. GLEN
reads them and **quotes them, nearly verbatim, into answers for end users** — for ca-30x30 that is
state-agency staff and conservation partners, often non-spatial. Write them as product copy, not as
notes to the next engineer (data-workflows#512, where issue prose reached a user as
"joining at res-8 avoids the ~11 pp overstatement that a coarse `GROUP BY` would introduce").

**Say:** what the asset is, what it is for, what resolution it is at, and the one thing a consumer
must know to use it correctly. Spell things out — "resolution 8", not "res-8".

**Do NOT put in a description:**
- issue or PR numbers, repo names (`data-workflows#506`) — those belong in the issue and the commit;
- defect magnitudes or what a previous consumer got wrong ("overstates conserved share by ~11pp");
- unexplained abbreviations (`pp`), bare column/asset keys as the subject of a sentence;
- shouted imperatives (`ALREADY A MEAN`, `do NOT re-aggregate`, `NEVER SUM`) — they read as
  scolding when quoted, and prose imperatives are exactly what leaks into an answer.

**Express a real constraint as a short SQL example instead** — it is clearer than an imperative and
does not leak as prose:

```sql
-- correct: combine cells weighted by land area
SELECT SUM((w1 + w2) * land_area_km2) / SUM(land_area_km2) FROM …
-- wrong: weighting by a cell COUNT assumes equal-area cells — H3 cells are not equal-area
-- wrong: taking the largest or any single cell's value overstates the share
```

> The count-weighted version of that example (`… * nland) / SUM(nland`) was what this file
> recommended until #522, and it is latitude-biased: over California (32.5N-42N) it returned a
> 25.684% conserved share against an area-weighted 26.135%. If a rollup asset exposes only a
> child-cell *count*, ship the child-cell *area* alongside it — the correct query should be the
> short one, not the one requiring an `h3_cell_area()` call the consumer has to remember.

The mechanical rules elsewhere in this file still apply on top of this: per-column text stays
**identical across assets** (the mcp-data-server#303 fold), the hex per-feature-duplication note
still has to be present and still has to match what `verify-stac.py` looks for (phrases like
"repeated on every … cell"), and the H3 area recipe still must not be inlined (#389). Plain register,
same guarantees.

**Publishing lags by ~15 minutes.** `mcp-data-server` refreshes its STAC cache on a **~15-minute**
cycle, so right after `rclone copyto` the agent (and the app) still read the previous text — verified
during #512, where `verify-stac.py` (which fetches S3 directly) saw the new copy while
`get_stac_details` returned the old, then agreed after the refresh. So: verify prose against the S3
URL for correctness, and wait out the cycle before judging what an agent or the app will quote. **No
cache-invalidation or restart is needed** — do not go reaching into the MCP's namespace for one.

**One text per column NAME per collection.** The `#303` fold is per column *name* across every asset
in the collection, and **first-seen wins**, so a column documented differently on two assets loses
one version silently. Two traps, both hit in #512:
- Adding a new hex-like asset with its own wording for `h10`/`h9`/`h8`/`h0` meant the older asset's
  text won — and that text said "one row per (feature, h10) pair", which was true there and **false**
  for the new per-cell assets. Keep shared H3 columns grain-neutral and identical; state grain in the
  asset `description`, which is always rendered.
- Appending a hex-only clause to a column that also exists on the flat GeoParquet (e.g. "…repeated on
  every hex cell — dedup first") makes the two differ, so the clause is dropped. Put that note in the
  hex asset's `description` instead. After editing, check no column name carries two different texts
  within the collection — `verify-stac.py` reports this as `column-description-divergent`
  (ADVISORY today; it becomes HARD once the pre-gate catalog is fold-clean, #509).

**The title and description state the FOOTPRINT, not which tranche you ingested.** A set of
whole administrative or hydrologic units is **never** a state extent, and a consumer — human or
model — trusts the title over the geometry. `usgs-nhdplus-hr-flowline` was titled *"(California)"*
and said *"COVERAGE IS CALIFORNIA ONLY"*, both true about which VPUs had been ingested and both
read as claims about the footprint, which is 13 whole HU4 units with **30.3% of its stream length
in Nevada, Utah, Oregon and Arizona**. A model skipped the California mask and its headline number
was 8.5 points wrong — the same mechanism as the pinyon-juniper defect (#505). So:

- **Title the unit set** — "…(13 California hydrologic units)", not "…(California)". Same for
  counties, ecoregions, watersheds, and every later tranche of a national build.
- **State the footprint near the top of the description**: what the units are, that they are not
  clipped to the region, how much lies outside, and the mask a region-level statistic needs
  (for California, join `h8` + `h0` against the `ca30x30-ecoregion` hex). Give the mask as a short
  SQL example, per the register rules above.
- **Never write "X ONLY" for "only the X tranche is ingested so far"** — say the ingest scope and
  the footprint as two separate facts.
- The `bbox` is usually already correct; it is the prose that lies. `verify-stac.py` flags a title
  naming one US state whose bbox reaches >1° outside it with no footprint sentence
  (`title-names-state-but-bbox-exceeds-it`, ADVISORY) — the fix is the sentence, not a narrower bbox.

**Names and ids (Portolan, #1060).** A collection is `<bucket>/<path>/collection.json`, a
grouping node `<bucket>/<path>/catalog.json`, one node per folder. The `id` is the folder path
from the root with the bucket name minus `public-`: `public-tpl/landvote/collection.json` has
id `tpl/landvote`, the bucket node `public-tpl/catalog.json` has id `tpl`. Never write a
`stac-collection.json`: those are generated copies for apps that still read the old URLs.

**collection.json MUST include:**

- **License — REQUIRED on every collection: an accurate SPDX `license` plus a `{"rel": "license"}` link.**
  The licence is the whole of this repo's say in redistribution: the mirror tier routes on it, so a
  wrong value over- or under-publishes data.
  - **Use the SPDX id upstream actually granted, with evidence** (`CC-BY-4.0`, `CC-BY-NC-4.0`,
    `CC-BY-SA-4.0`, `CDLA-Permissive-2.0`, `public-domain`; US federal works are `public-domain`).
    NonCommercial and ShareAlike are fine but must be recorded as such. Never guess `proprietary`.
  - **The test is decidability:** a reader must be able to tell whether we may redistribute, and
    under what restrictions. An SPDX id settles it alone. A placeholder (`other`, `various`,
    `proprietary`) settles nothing alone: it needs a licence link that IS the terms document
    (WDPA's `protectedplanet.net/en/legal`) or a description that states the terms
    (`license-terms-not-stated`, ADVISORY, #651). Use `other` only when no SPDX id applies, and
    `various` only for a meta-collection whose children genuinely differ. A meta-collection (one
    with `child` links) may omit the link, since each child carries its own; `verify-stac.py`
    requires it on leaf collections, and always for `proprietary`.
  - **Unconfirmed or ungranted terms are stated plainly**, including "no grant has been located".
    Never assert an SPDX id upstream did not grant, and never name a `licensor` when no licence was
    granted (`rivers/american-rivers/*` asserted `CC-BY-4.0` with no licensor;
    `hazard/mid-century-habitat-climate-exposure` asserts it while its description says the terms
    "require confirmation"). Do not invent a terms URL to clear the gate: if no public terms page
    exists, the finding stands, and the facts go in the description and the issue.
  - **One terms page grants one thing.** Two collections citing the same licence URL declare the
    same `license` (`license-inconsistent-for-terms`, ADVISORY; `wdpa` and `wdoecm-may-2026` cite
    the same Protected Planet page as `proprietary` and `other`).
  - **Match the provider's access model; never exceed it.** "No redistribution", "non-commercial
    only" or "academic use only" are not reasons to keep data out of a public bucket. If the
    provider serves open downloads under written terms alone (UNEP-WCMC, Protected Planet/WDPA),
    host it in an ordinary `public-*` bucket and let the licence travel with the data (field, link,
    terms in the description). If the provider requires a login before the first download, the data
    goes behind an equivalent gate here, and that is a scoping question for the issue.
  - **Obligations on the licensee are Carl's, as PI** ("notify the Director", "request permission
    for commercial use", "cite as …"). State them in the description and note them in the issue
    for Carl. Do not block the build on them or treat a published layer as a breach.
  - **One exception: data contributed directly to us, where no terms were ever published.** No
    citation, no attribution and no URL is a complete provenance, not missing metadata, and the
    link rule would otherwise be unsatisfiable. Publish a terms statement beside the data
    (`s3://<bucket>/<dataset>/LICENSE.md`) and link it. It must **grant nothing**: it records that
    the data was contributed directly, with no public source, citation or named attribution, no
    redistribution right, and reuse elsewhere needing the owner's permission. Keep
    `license: "proprietary"` (no grant, so not mirrored). `verify-stac.py` reports
    `license-terms-self-hosted` (ADVISORY) for any licence link into our own bucket, so this is
    never mistaken for an upstream grant. Worked example: `high-seas/mpa-candidates` (#579). This
    licenses no guessing elsewhere: for data with a real publisher, an absent terms page leaves
    the finding standing.

- **Provenance — record the access date and the staged raw's fingerprint (#417).** A provenance
  *chain* (`rel: about` to the landing page, `rel: source` to where you actually read it,
  `providers` producer → host → processor) is not enough on its own: without a **date** it cannot be
  resolved to an edition, and the date is unrecoverable later. Publishers overwrite in place and
  links rot, at which point your staged copy plus its checksum *is* the provenance. On the
  collection, record:
  - `sci:citation` (add the scientific extension) carrying the **access date** — machine-readable,
    so a downstream consumer cites the STAC rather than a bucket listing;
  - `version` (version extension) **only if upstream publishes an edition label** — `fveg22_1` yes,
    a guessed "October 2025" no;
  - `created` / `updated` on the collection, and **`created` per asset**, each measured from the
    object itself — this is what keeps "which asset came from which conversion" answerable (#549,
    where a flat and hex built 33 days apart carried different `_cng_fid` numbering);
  - the staged raw's **path, size and checksum in the description** — recomputed from the object,
    never transcribed.
  ⛔ **Do NOT add a `raw` asset** whose href points under `raw/`, tempting as it is: the
  mirror-scope auditor keys the `raw/` backup exclusion on STAC asset hrefs, so a raw asset flips the
  whole bucket into the mirrored-exempt list (#545 — how `population` ended up mirroring 10 GiB of
  re-downloadable source). Description text is just as citable and carries no href.
  ⛔ **Never let a number that isn't an edition stand in for one.** A temporal extent is content
  coverage; a product-line name (`nwi-v2`) is not a release; a derived file's mtime is the
  conversion, not the pull. All three were read as edition stamps downstream and produced retracted
  claims. If the edition is not determinable, state that plainly in the description.

- **Temporal extent — RFC 3339, or the dataset vanishes from the served catalog.** Every
  `extent.temporal.interval` endpoint must be a full RFC 3339 date-time with a timezone
  (`"1920-05-15T00:00:00Z"`), or `null` for a genuinely open start/end. This is not
  cosmetic: pystac parses these **eagerly** when it loads a collection, so one malformed
  value makes the entire collection fail to load for every MCP consumer — the dataset
  simply isn't there, with nothing but a warning in the server log. Seven BLM MLRS
  mineral collections shipped this way and were invisible for weeks.
  **When composing the string from a query result, slice the date part explicitly**
  (`str(v)[:10]`): the MCP `query` tool renders a DuckDB `DATE` as
  `"1974-03-01T00:00:00.000000"`, so appending `"T00:00:00Z"` to the raw value produces a
  doubled time component. `verify-stac.py` HARD-fails a non-RFC-3339 endpoint, a missing
  interval, and a start that is after its end.

- **Navigation links — every collection needs all four:**

  ```json
  "links": [
    {"rel": "self",   "href": "https://s3-west.nrp-nautilus.io/<bucket>/<path>/collection.json", "type": "application/json"},
    {"rel": "root",   "href": "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json",   "type": "application/json"},
    {"rel": "parent", "href": "../catalog.json",                                                  "type": "application/json"}
  ]
  ```

  Rules:
  - `self` = the node's own S3 URL, absolute.
  - `root` = always the NRP root catalog (`public-data/stac/catalog.json`).
  - `parent` = the catalog that holds this one as a `child` link. For a top-level bucket node this is the root catalog. For a nested node (e.g. `public-rivers/american-rivers/dam-removal/`) this is the grouping catalog (`public-rivers/american-rivers/catalog.json`), **not** the root.
  - `child` (on a catalog only; collections hold no children) = `"rel": "child"` (not `"item"`) for every node below it.
  - Links within a bucket are relative (`../catalog.json`, `./landvote/collection.json`); links to the root or another bucket are absolute. `"rel": "item"` is for individual STAC Items (features), not Collections.
  - **Without `self`/`root`/`parent`, GLEN cannot traverse the tree and the collection won't expand.**

- **Asset keys encode the dataset, not the format.** Never use generic keys (`pmtiles`, `geoparquet`, `h3-parquet`, `parquet`, `hex`) — they collide and break downstream apps. Use `{last-segment}-{format}`:

  | Asset | Pattern | Example (`--dataset census-2025/sldl`) |
  |---|---|---|
  | GeoParquet | `{name}-parquet` | `sldl-parquet` |
  | PMTiles | `{name}-pmtiles` | `sldl-pmtiles` |
  | H3 hex | `{name}-hex` | `sldl-hex` |
  | COG | `{name}-cog` | `sldl-cog` |

  Multi-layer collections: prefix with collection context (`cpad-holdings-parquet`, `cpad-units-hex`).

- **A collection that is refreshed in place keeps its asset keys across releases.** When a refresh
  repoints an existing collection at a new dated prefix (`public-gbif/2026-06/` → `2026-09/`), the
  data moves and the keys do not: `gbif-hex`, never `gbif-hex-2026-09`. The collection id plus the
  asset key is what consumers resolve at runtime, so a release in the key forces every app to edit
  code at each refresh — the cost the stable collection exists to avoid (#780). Carry the release
  in the `href`, the asset `title`, and the collection `version`. Keep dated *prefixes*: they keep
  editions immutable, make the cutover atomic, and keep a schema change (2026-09's `specieskey`
  backbone switch) visible rather than silent. This does not apply to editions published side by
  side as separate datasets (`padus-4-1`, `census-2024`); those are different collections.

- **Hex asset `href` MUST use the Hive-partitioned glob — never a bare directory:**
  - ❌ `.../census-2025/sldl/hex/`
  - ✅ `.../census-2025/sldl/hex/h0=*/data_0.parquet`

- **Hex partitions: add the partition extension fields beside the hex asset, never instead of
  it** (Carl, 2026-11-19, datasets#340). Portolan describes partitioned data with collection-level
  `partition:*` fields. Add them, and keep the hex asset: consumers find hex by its asset key, a
  collection can hold several hex outputs, and only the asset carries `h3:*`, its own
  `table:columns` and `created`.

  ```json
  "stac_extensions": [...,
    "https://schemas.portolan-sdi.org/incubating/partition/v1.0.0/schema.json",
    "https://stac-extensions.github.io/storage/v2.0.0/schema.json"],
  "partition:scheme": "hive",
  "partition:strategy": "h3",
  "partition:keys": [{"name": "h0", "type": "int64", "description": "H3 resolution-0 cell id"}],
  "partition:glob": "s3://<bucket>/<dataset>/hex/h0=*/data_0.parquet",
  "partition:file_count": 122,
  "storage:schemes": {"nrp": {"type": "custom-s3",
    "platform": "https://s3-west.nrp-nautilus.io", "bucket": "<bucket>"}}
  ```

  Clients, rashid included, read a bare `s3://` URL as Amazon S3, so the `storage:schemes`
  entry is what points the glob at NRP (Portolan PORTO-FMT-066, #1025). Its `bucket` is the
  bucket in the glob. An asset or alternate whose `href` is `s3://` adds
  `"storage:refs": ["nrp"]`. `verify-stac.py` fails a glob without them
  (`partition-storage-*`).

  Each key is an object, not a bare string; a per-year raster hex has `year` (`int32`) before
  `h0`, with the glob `hex/year=*/h0=*/data_0.parquet`. The glob is `s3://`, because HTTPS
  cannot be listed. Take `partition:file_count` from `prefixes` in `<dataset>.checksums.json`,
  which cng-datasets writes beside the data (or `cng-datasets checksums` backfills). rashid still
  reports the hex asset's glob href (PTL-AST-012) and its missing `file:checksum` (PTL-AST-003).
  These two findings are a known deviation, raised with Portolan in
  [portolan-spec#278](https://github.com/portolan-sdi/portolan-spec/issues/278); do not drop the
  asset to clear them.

- **Any vector asset with named layers** (PMTiles, GDB, GPKG, etc.) MUST include `"vector:layers": ["<name>"]`. For PMTiles the layer name = last segment of `--dataset`.

- **`table:columns`: one column dictionary on the collection (Portolan PORTO-FMT-046/048, glen#441).**
  The collection carries a top-level `table:columns` listing **every column of every data
  asset** (flat GeoParquet, hex, PMTiles) once, each with `name`, `type`, `description` and, for
  coded columns, `values`. That dictionary is the single place a column is described.

  An asset carries its own `table:columns` **only where its schema differs** from the
  dictionary, and then with **`name` and `type` only**: no descriptions, no `values` (they come
  from the dictionary by name). An asset with no list of its own is described by the whole
  dictionary. In practice:
  - **GeoParquet asset:** the dictionary covers it, geometry column included (`Shape`, `geom`
    or `geometry`). It keeps a list only when another asset adds columns it lacks, such as the
    hex's `h*` indexes.
  - **Hex asset:** almost always keeps a list, because it drops the geometry and adds `h0`,
    `h8`, `h9`, `h10` etc. A hex with no list inherits the dictionary's geometry column, and
    `verify-stac.py` HARD-fails that (`hex-has-geom-column`).
  - **PMTiles asset:** keeps a list with the tile types (String/Number/Boolean, coarser than the
    parquet's); see the PMTiles bullet below.
  - **COG assets**: no `table:columns` (not SQL-queryable).

  Write each column's description once, true for every asset that has the column. A note that
  holds for one asset only (a hex dedup warning) goes in that asset's `description`, never in a
  second text for the column. `verify-stac.py` HARD-fails a column the dictionary does not
  cover (`column-not-in-dictionary`) and a column described two different ways
  (`column-description-divergent`). It reports the older per-asset shape as ADVISORY
  (`table-columns-per-asset`) while the catalog migrates. To rewrite an existing collection,
  use `scripts/portolan-columns.py <stac-url> --out /tmp/pc`, which builds the dictionary from
  the asset lists, keeps names and types where an asset differs, adds the `rel: pmtiles` link,
  and refuses a collection whose assets disagree on a description or on coded `values`.

- **`_cng_fid` is the universal per-feature id — REQUIRED on every vector asset, flat GeoParquet *and* hex (#369).** cng-datasets `convert_to_parquet` synthesizes it on every conversion (always, additive, row-unique), so one uniform key works for dedup / `COUNT(DISTINCT)` across all datasets instead of per-dataset id discovery (the over-count class behind #309). Source ids (`ramsarid`, `tpl_id`, `GEOID`) may accompany it for cross-collection joins but never replace it. `verify-stac.py` **HARD**-fails a vector flat GeoParquet (has a geometry column) or a vector hex that lacks `_cng_fid`; if the data genuinely lacks it, reprocess through cng-datasets. **Exempt:** raster-derived hex (a raster reduce into H3, not a feature conversion — detected as a hex/`h0=*`-partitioned asset in a collection with no vector source; covers carbon/ghs-pop *and* the richness/cwhr/gbif reductions). A **non-spatial** parquet table (no geometry, not a hex) is **ADVISORY** — it may be a feature fact table that should carry `_cng_fid` (e.g. tpl `…-funding`) or a legit lookup/crosswalk/coefficient/scores table; use judgment.

- **PMTiles: a `rel: pmtiles` link AND the asset, with a tile-accurate column list.** Portolan
  reaches PMTiles through a collection-level link (PORTO-FMT-011):
  `{"rel": "pmtiles", "href": "<same href as the asset>", "type": "application/vnd.pmtiles",
  "title": "…", "pmtiles:layers": ["<source-layer>"]}`. **Keep the PMTiles asset as well**
  (FMT-013 allows both): the deployed GLEN apps read the asset. `verify-stac.py` HARD-fails a
  missing link (`pmtiles-no-link`) and a link with no matching asset.

  GLEN and app authors learn which fields are stylable from the PMTiles asset's columns, so
  the asset keeps a `table:columns` list of **`name` + `type`** for the fields actually in the
  tiles (data-workflows #283/#320). Our tippecanoe step keeps all attribute columns, so the
  tile field set is `GeoParquet attrs − geometry + _cng_fid`, with types coarsened to
  String/Number/Boolean. Descriptions and coded `values` come from the collection dictionary.
  - Keep `vector:layers` (the source-layer id list).
  - **Continuous (choropleth) layers:** state the **nodata sentinel** and the intended value
    column (e.g. SVI `RPL_THEMES = -999`) in that column's dictionary description, or in the
    PMTiles asset's `description` if it holds for the tiles only.
  - The rare genuine subset (e.g. SVI, where tippecanoe really did drop columns) is read from
    the PMTiles footer; list only the fields present.
  - Gate with `scripts/lint-stac-pmtiles-fields.py` (run by `verify-stac.py`); it requires
    `name` + `type` and does not require descriptions.

- **Hex assets MUST declare their H3 resolutions explicitly** via `h3:native_resolution` and `h3:parent_resolutions` on the asset itself. Column-name presence (`h10`, `h9`, …) is not enough — downstream tools shouldn't have to enumerate `table:columns` to find out what resolutions exist. `h3:native_resolution` is the finest resolution (one row per feature-cell at this res); `h3:parent_resolutions` is the list of rollup resolutions, which MUST include `0` (the partition key).

- **Vector (GeoParquet/PMTiles) assets MUST flag per-feature ROW duplication — and you MUST first decide whether it is *true* duplication or *real* multi-row data.** A source file often stores one logical feature as several rows sharing a feature id (a Ramsar site split into polygon parcels; a ballot measure spanning multiple counties). Two opposite causes demand opposite rules, and confusing them silently corrupts answers (data-workflows #309):
  - **REPEATED** — the per-feature value is *copied* onto every row (e.g. a measure's total funds repeated on each county row). A raw `SUM` double-counts → **dedup by the key first** (`SELECT DISTINCT key, col …` or `GROUP BY key`), and `COUNT(DISTINCT key)` is the feature count.
  - **VARIES** — genuinely distinct per-row records that share a key (e.g. one conservation site funded by several *sponsors*, each a *different amount*). Here `SUM` is **correct** and dedup would **undercount** by dropping real rows. A repeated polygon + repeated attributes is NOT proof of duplication — a sponsor split looks identical except the varying amount.

  **Two duplication axes — and `_cng_fid` only fixes one of them.** cng-datasets always assigns `_cng_fid` as a synthetic id that is *one per input row* (never derived from a source id). So:
  - **Axis 1 — feature → H3 cell** (hexing makes one polygon span many cells). Dedup key = `_cng_fid` (or `h<N>`). `COUNT(DISTINCT _cng_fid)` collapses the cell expansion. This is the standard hex guidance below.
  - **Axis 2 — upstream source rows** (the *input file* already holds several rows per logical entity). Dedup key = an **upstream domain id** (`ramsarid`, `landvote_id`, WDPA `SITE_ID`). `_cng_fid` is unique per row, so it does NOT collapse this — `COUNT(DISTINCT _cng_fid)` still counts rows/polygons, not entities.

  For most datasets each input row *is* one logical feature, so the two keys coincide and only axis 1 exists — that is why the standard guidance leans on `_cng_fid`. Axis 2 only appears in files with upstream duplication (ramsar, landvote); there the domain id is the dedup key, and **the hex asset must also carry that domain id** or it cannot be deduped to entities (e.g. landvote's hex carries only `_cng_fid`, so it can't be reduced to distinct measures — a gap). Auditing on a per-row id always reports "clean", masking axis 2.

  **The decisive test is data-backed: does the value VARY within the key?** Do NOT guess the key from a column name — a 34%-blank source id (PAD-US `Source_PAID`) or a class label that covers thousands of parcels (Landmark `name`) fakes duplication, and a per-row id (`_cng_fid`) hides it. Run the auditor with the *upstream domain id* as `--key` (it uses the duckdb-geo MCP, not local duckdb):
  ```bash
  scripts/audit-feature-dup.py <parquet-url|stac-url --asset KEY> --key <feature-id-col>
  ```
  It reports rows vs `COUNT(DISTINCT key)`, warns on blank keys, classifies each column REPEATED vs VARIES, and quantifies raw-vs-deduped `SUM` inflation. Then document the verdict in the collection's column dictionary (or in one asset's `description` when it holds for that asset only): name the key, mark REPEATED columns "dedup before SUM", and (if any) note VARIES columns are safe to SUM. A clean one-row-per-feature file needs no note.

- **Hex assets MUST flag per-feature duplication — at the hex ASSET-description level, NOT per-column.** One hex row = one (feature, cell) pair, so any column that represents a per-feature total — area (`GIS_Acres`, `SHAPE_Area`), length (`SHAPE_Length`), population, count, amount, funding, intensity — is repeated on every cell the feature covers. Put this warning (name the pattern + the **dedup key**, list the affected columns) in the **hex asset's `description`**, because the mcp-data-server#303 renderer keeps per-column descriptions identical across the flat and hex (single authority) and would silently drop a per-column note that differs between them — whereas the per-asset `description` line is always rendered. `verify-stac.py` accepts the note at the asset (or collection) level. (Raster hex: the asset note states reducer semantics instead — e.g. "`sum` reducer, SUM is the catalog total" or "mean density → × cell area for totals".) The two safe patterns:
  - **SUM after dedup** (the attribute is a real per-feature value): `SELECT DISTINCT <feature_key>, <attr> …` or `ROW_NUMBER() OVER (PARTITION BY <feature_key>)` before aggregating.
  - **Area/extent from the H3 footprint** (when there is no trustworthy source value): the generic recipe — `SUM(h3_cell_area(h<N>, 'km^2'))` over DISTINCT cells, exact per cell, **never** a nominal per-resolution constant — lives in `mcp-data-server/h3-guide.md`. **Do NOT inline that formula into the column description** — it is generic guidance GLEN already reads from the h3-guide, and a copy baked into STAC goes stale and becomes actively harmful (a nominal-constant copy undercounted the ca-30x30 California extent ~6%, mcp-data-server#294 / #389). Just flag the column as a per-feature total not to be SUMmed on hex; the agent derives area from the h3-guide.

  Columns that are safe to aggregate on hex (H3 indexes, `_cng_fid`, `bbox`) don't need a warning. If no column on the hex asset is safe to SUM, say so once in the collection description too.

  ```json
  "table:columns": [
    {"name": "GEOID", "type": "string", "description": "…"},
    {"name": "ALAND", "type": "int64", "description": "Land area in m² of the source district polygon."},
    {"name": "geometry", "type": "geometry", "description": "Feature geometry (GeoParquet)"},
    {"name": "h10", "type": "uint64", "description": "H3 cell ID at resolution 10 (native resolution)."},
    {"name": "h9",  "type": "uint64", "description": "H3 cell ID at resolution 9."},
    {"name": "h8",  "type": "uint64", "description": "H3 cell ID at resolution 8."},
    {"name": "h0",  "type": "int64",  "description": "H3 cell ID at resolution 0, used as the partition key for hive-partitioned reads."}
  ],
  "assets": {
    "sldl-parquet": {
      "href": "https://…/sldl.parquet",
      "type": "application/x-parquet",
      "title": "…",
      "table:columns": [
        {"name": "GEOID", "type": "string"},
        {"name": "ALAND", "type": "int64"},
        {"name": "geometry", "type": "geometry"}
      ]
    },
    "sldl-hex": {
      "href": "https://…/sldl/hex/h0=*/data_0.parquet",
      "type": "application/x-parquet",
      "title": "…",
      "description": "One row per (district, h10 cell). ALAND is repeated on every row a district covers — never SUM(ALAND) on hex data; dedup first (SELECT DISTINCT GEOID, ALAND). For area from the H3 footprint see the h3-guide.",
      "h3:native_resolution": 10,
      "h3:parent_resolutions": [9, 8, 0],
      "table:columns": [
        {"name": "GEOID", "type": "string"},
        {"name": "ALAND", "type": "int64"},
        {"name": "h10", "type": "uint64"},
        {"name": "h9",  "type": "uint64"},
        {"name": "h8",  "type": "uint64"},
        {"name": "h0",  "type": "int64"}
      ]
    }
  }
  ```

  For **coded categorical** columns, the description MUST list all valid values in `CODE=Definition, …` format and include a `"values"` array. Discover actual values via DuckDB before writing:
  ```sql
  SELECT column_name, COUNT(*) AS n FROM read_parquet('s3://…') GROUP BY column_name ORDER BY n DESC
  ```
  Example:
  ```json
  {"name": "owner_type", "type": "string",
   "description": "Owner type code. Values: FED=Federal, STAT=State, LOC=Local, NGO=Non-governmental/non-profit, TRIB=Tribal/Indigenous, PVT=Private, UNK=Unknown",
   "values": ["FED", "STAT", "LOC", "NGO", "TRIB", "PVT", "UNK"]}
  ```
  Missing definitions cause LLM agents to guess values (e.g. `WHERE owner_type = 'Federal'` instead of `'FED'`) and return empty results.

- **Categorical rasters (COG assets with discrete pixel-value classes):** the COG asset's `raster:bands[0]` MUST include `classification:classes` (STAC classification extension v2.0.0). Each entry: `{ value, name, description, color_hint }` where `color_hint` is a 6-character RGB hex (no leading `#`). Add `https://stac-extensions.github.io/classification/v2.0.0/schema.json` to `stac_extensions`. Do **not** use the legacy `class_values` field from the raster extension — GLEN reads `classification:classes` and `color_hint` to build both the discrete legend swatches and the titiler categorical colormap; without those colors the layer falls back to a continuous gradient. Use the dataset's standard published palette where one exists (NLCD MRLC colors, etc.); otherwise pick distinguishable accessible colors and note the choice in the asset description.
  - ⛔ **Fill / no-data codes NEVER appear in `classification:classes` (#628).** That list is exactly what a consumer turns into a render colormap, so every entry in it gets *painted*. A fill code equal to the band `nodata` is at least masked and costs only a junk legend row; a fill code that is **not** the declared nodata paints solid over real ground — LANDFIRE VCC shipped `-1111` grey and `32767` white across ~6% of CONUS that way, and a client app cannot work around it because the raster branch of GLEN's catalog reader takes `classification:classes` verbatim with no config override. Left out of the list, a fill value maps to nothing and renders transparent — which is what fill should do. Document fill codes in the collection description and the hex asset description (the no-data-sentinel rule below), never as classes. `lint-stac-categorical.py` HARD-fails both forms, so `verify-stac.py` does too.
  ```json
  "stac_extensions": [
    "https://stac-extensions.github.io/raster/v1.1.0/schema.json",
    "https://stac-extensions.github.io/classification/v2.0.0/schema.json"
  ],
  "assets": {
    "nlcd-cog": {
      "raster:bands": [{
        "name": "land_cover_class", "data_type": "uint8", "nodata": 0,
        "classification:classes": [
          {"value": 11, "name": "Open Water", "description": "…", "color_hint": "466B9F"},
          {"value": 41, "name": "Deciduous Forest", "description": "…", "color_hint": "68AB5F"}
        ]
      }]
    }
  }
  ```

- **Per-feature row duplication / NULL finest-parent cells / no-data sentinels (data-workflows #309, gated by #311).** Three aggregation traps the GLEN accuracy sweep surfaced — document each on the relevant asset:
  - **Repeated features (polygon/point assets).** Handled by the REPEATED-vs-VARIES per-feature row-duplication rule above — run `scripts/audit-feature-dup.py` to get the verdict and document it. `verify-stac.py`'s `polygon-row-dup-candidate` **ADVISORY** is just the automatic CI tripwire that flags a `rows ≫ COUNT(DISTINCT id)` candidate; treat it as a prompt to run that auditor, not a defect on its own (the signal over-flags — the column may be a label or provenance key, not the feature id).
  - **NULL finest-parent cells.** If the hex build caps very large features at a coarser native resolution (WDPA: `h9` is NULL for the 1,297 biggest features, `h8` is complete), the hex asset description MUST name the complete column and say how to use each feature's **finest** cell: the fine column where it is set, the coarse column only for the rows where the fine one is NULL (join those through `h3_cell_to_parent(other.h9, 8) = h8`). Do NOT tell consumers to roll every feature up to the complete coarse column: that credits a whole coarse cell to a feature touching one of its children and overstates coverage (#880: an h8 rollup of WDPA turned 388 ecoregions at ≥17% protected into 418, and 248.5M people in PAs/OECMs into 385.5M). `verify-stac.py` **HARD**-flags an undocumented NULL finest hex column.
  - **No-data sentinels.** Document sentinel/fill codes (e.g. land-cover `0`/`200`) so consumers `WHERE col NOT IN (...)` before `SUM`/`AVG` — an undocumented sentinel poisons aggregates to `NaN`.

  ⛔ **MEASURE every added column's range and sentinels — never document one from upstream docs or
  memory.** When a build introduces columns new to this catalog, run one query per new column
  (`MIN`/`MAX`, `COUNT(*) FILTER (WHERE col < 0)`, distinct count) *before* writing STAC. This is
  the #518 lesson generalised, and it recurred three times in one session while fixing #518
  (data-workflows #205/#525):
  - `-9999` on four NHDPlus VAA columns (and `-9` on a fifth) — **the same 2,745 rows** — was
    documented nowhere in the first draft; an unfiltered `AVG(slope)`/`MIN(totdasqkm)` is poisoned.
  - Worse than omission: a sentinel note copied from upstream documentation said "check for
    negative values", which would have told consumers to discard **real** below-sea-level
    elevations (10,349 rows, min −85.61 m in Death Valley). **A negative value is not automatically
    a sentinel** — filter the exact sentinel (`<> -9998`), never a sign test, unless you have
    measured that no legitimate negatives exist.
  - A `values` array copied from a sibling collection missed 13 codes actually present. Coded
    domains come from the authoritative source table (#294), and `values` from the ingest.
  Record the measured ranges in the dataset's `BUILD.md` so the next reader inherits evidence
  rather than assumption — see `catalog/usgs-nhd/k8s/nhdplus-hr/BUILD.md` for the pattern.

- **Point datasets:** `description` or `"processing:notes"` MUST state each point resolved to one H3 cell at the processing resolution, and name the resolution. Example: *"Point observations were hexed to H3 resolution 10 (each point → one ~15 000 m² cell). Multiple points within the same cell are not deduplicated."*

## Step 5b: Ship a default style with the data

Every collection says how to draw itself. This is a Portolan rule (PORTO-CORE-069/070,
PORTO-FMT-014/015), and it means an app, or any other Portolan client, gets a sensible map from
the catalog alone instead of each app re-inventing the paint in its own `layers-input.json`.

**PMTiles → a MapLibre style file.** One or more complete MapLibre GL style v8 files in a
`styles/` directory beside the collection JSON, each registered as a collection-level asset:

```json
"style-fee": {
  "href": "https://s3-west.nrp-nautilus.io/public-padus/padus-4-1/fee/styles/fee.json",
  "type": "application/vnd.mapbox.style+json",
  "title": "Fee lands by GAP status",
  "description": "Features coloured by GAP status: dark green 1, green 2, blue 3, grey 4.",
  "roles": ["style", "default"]
}
```

- The file sets `version: 8`, a `name`, `sources.data` = `{"type": "vector", "url":
  "pmtiles://<path from styles/ to the .pmtiles>"}` (e.g. `pmtiles://../../fee.pmtiles`; a bare
  relative path does not load in MapLibre), and every layer has `source: "data"` and
  `source-layer` = the PMTiles asset's `vector:layers` entry.
- Polygons get a `fill` layer plus an outline `line` layer; lines a `line`; points a `circle`.
- Several styles (one per interesting attribute) are welcome; **exactly one per PMTiles file
  carries the `default` role** (glen matches a style to its file, glen#440). Put `default` on
  a lone style too.
- `description` says what the colours mean, in the user-facing register below.
- Legend and hover hints go in the style's `metadata` under `glen:` keys
  (`glen:legend` = `{type, classes, label}`, `glen:tooltip_fields`), which MapLibre ignores.

**COG → a `renders` entry**, since Portolan has not settled raster style files yet
(portolan-spec#41). Add the render extension
(`https://stac-extensions.github.io/render/v2.0.0/schema.json`) and one entry per COG with the
same values the apps pass to titiler:

```json
"renders": {"v2-irrecoverable-2024": {"title": "Irrecoverable carbon 2024",
  "assets": ["v2-irrecoverable-2024-cog"], "colormap_name": "reds", "rescale": [[0, 150]]}}
```

A categorical COG whose colours are embedded as a colour table needs no entry.

`raster-workflow` (cng-datasets 0.16.0 and later) writes `s3://<bucket>/<dataset>.render.json`
with one render per COG it wrote: the colour table when the COG has one, otherwise `viridis`
over the 2nd-98th percentile in real units. Add `title` and `assets` to each entry and put it
under `renders`. It is a default, not the answer: diverging data, a categorical raster without a
colour table, or log-scaled data needs `cng-datasets cog-render ... --colormap`, `--rescale` or
`--colormap-json`, run in a job.

**Where the colours come from.** When any GLEN app already shows the layer, reuse its paint:
`scripts/app-styles.py` reads every app's `layers-input.json` (the list is glen-ops `APPS.md`),
picks one style when apps disagree (most apps wins, then the app named for the bucket), and writes
the style files and the patched collection to a scratch directory, with a report of every choice.

```bash
scripts/app-styles.py --fetch --out /tmp/styles --only public-padus   # then review /tmp/styles/report.md
scripts/verify-stac.py --no-data /tmp/styles/public-padus/padus-4-1/fee/collection.json
```

Then upload `/tmp/styles/public-padus/` (only styles/ files and the patched collection JSON are
in it) from a publish job, through a ConfigMap; nothing uploads from your machine (AGENTS.md,
Hard Boundary 1).

**For a new dataset no app shows yet, the default is a considered style on its primary
variable, built from the data the way you write its STAC.** Part of every ingest, before any app
draws the layer:

1. Examine the data: `scripts/default-style.py profile <collection-url>` lists each PMTiles
   file's attributes (type, distinct count, range or values) beside the column descriptions.
2. Decide which variable is primary: a categorical one, or a continuous one if that is the main
   thing the data measures. An identifier, a name or a per-feature area is not a variable.
3. Build the style on it, with a sentence on why that variable:

```bash
scripts/default-style.py build <url> --asset d-pmtiles --column CLASS --kind categorical \
  --label "habitat class" --why "..." [--colors '{"A":"#..."}'] [--labels '{"A":"..."}'] --out /tmp/styles
scripts/default-style.py build <url> --asset d-pmtiles --column VALUE --kind continuous \
  --label "..." --why "..." [--palette ylorrd] [--unit "%"] [--nodata -9999] --out /tmp/styles
```

Categorical colours the most frequent values (counted in the GeoParquet through the duckdb-geo
server), labelled from the column's `CODE=Definition` description, the rest as Other; give
`--colors` for classes that have a meaning (wildfire red, GAP greens) and it also sets the legend
order. Continuous shades quantile classes of the real range, with missing values in no-data
grey. `A/B` as the column shades a ratio of two columns. Both write `glen:legend` classes.

`cng-datasets style-profile` and `cng-datasets style` (0.16.0) are the same profile and build
with the same flags, run in a job. They read the GeoParquet directly instead of through the MCP,
and write only the style JSON (`--output s3://.../styles/<stem>-<column>.json`), so the job
still adds the style asset to the collection and runs the guard. Pass `--collection` and
`--asset` for `CODE=meaning` labels.

A one-colour default is refused (`stac-publish-guard.py` and `verify-stac.py`) unless the data
really has no variable worth showing, such as an outline with no attributes or tiles that carry
only identifiers. Then `--single-colour "why"` records the reason as the style's description
and `glen:single_colour_reason`. An app that later adds the layer should read the catalog style
rather than copy it.

**A recipe job that overwrites a live collection** (a `*-publish-stac.yaml` that copies a
ConfigMap file over `collection.json`) would drop the styles, renders and thumbnail. Run
`scripts/stac-publish-guard.py` before each such `rclone copyto` (its docstring has the job
snippet); it merges them back from the live collection.

`verify-stac.py` fails a malformed style asset (wrong media type, not under `styles/`, no title,
not exactly one `default` per PMTiles file), a `style-fallback-*` default, and a one-colour
default with no `glen:single_colour_reason`; it advises `pmtiles-no-style` on a PMTiles
collection without one.

### Thumbnail

Every collection with a default style or render carries a thumbnail drawn from it
(PORTO-CORE-067, #889). Build it after the style, and publish it with the collection:

```bash
scripts/thumbnail.py <collection-url> --out /tmp/thumbs   # writes thumbnail.png + the collection
```

It draws the first default style (PMTiles, MapLibre in headless Chromium via Playwright) or
the newest COG render (TiTiler `/cog/preview.png`, unscaled like the apps), and adds a
`thumbnail` asset (`image/png`). The guard keeps a live thumbnail the new file lacks.

In a job, without Chromium, use cng-datasets 0.16.0 instead. `cng-datasets vector-thumbnail
--style <style json> --parquet <gpq> --output <png>` draws the style with GDAL. It applies each
layer's `filter` and frames the drawn features, so a filtered-out placeholder does not widen the
view. A COG's thumbnail comes with its render (`<cog stem>.thumbnail.png`, named in
`render.json`). Either way, add the `thumbnail` asset yourself.
`verify-stac.py` fails a thumbnail that is not an image and advises `thumbnail-missing`.

## Portolan: deliberate divergences

The catalog follows the Portolan profile (tracker #1061), and rashid runs advisory in CI.
These findings are intentional. Do not "fix" them:

- **`public-domain` licence** (PTL-LIC-001) for US federal works, and **`proprietary`** where
  upstream grants nothing (PTL-LIC-003). Step 7 has the rules.
- **One `default` style per PMTiles file**, so a collection with several files has several
  defaults (PTL-VIZ-006).
- **Ids with capitals or a dot** (PTL-COL-003), inherited from folder names such as
  `overturemaps/2026-02-18.0/counties`: renaming the folder would move the data.
- **A COG is styled through `renders`**, not a style file (PTL-VIZ-002). Portolan has not
  defined raster style files yet (portolan-spec#41).
- **The hex asset's href is a glob, and it has no checksum** (PTL-AST-012, PTL-AST-003),
  raised in portolan-spec#278. Keep the asset beside the `partition:*` fields.
- **Absolute asset hrefs** (PTL-LNK-006): the data does not live beside every collection.
  `scripts/rashid-advisory.py` shims them locally.

## Step 6: Register in the parent sub-catalog

**The STAC catalog is a TREE.** Datasets belong in their domain/bucket sub-catalog, not the root. Root `public-data/stac/catalog.json` only links top-level sub-catalogs (e.g. `public-high-seas`, `public-padus`, `public-census`).

Before linking:
1. Check for existing sub-catalog: `curl -s https://s3-west.nrp-nautilus.io/<bucket>/catalog.json | jq '.links[] | select(.rel=="child")'`
2. Exists → add a relative child link there (`./<path>/collection.json`).
3. Brand-new bucket → create the bucket-level `catalog.json` (id = bucket minus `public-`), register children in it, then link it from root.

```bash
# In the publish job, so the edit lands on the live file:
rclone cat nrp:<bucket>/catalog.json > /tmp/parent.json
# append {"rel": "child", "href": "./<path>/collection.json", "type": "application/json", "title": "..."}
rclone copyto /tmp/parent.json nrp:<bucket>/catalog.json
```

Only touch the root when adding a **new** top-level sub-catalog.
