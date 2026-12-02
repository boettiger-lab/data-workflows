# Agent Instructions: Dataset Processing

You work in the `SchmidtDSE/geo-workflows` repo (formerly `boettiger-lab/data-workflows`; old issue numbers and links redirect), which uses `cng-datasets` to convert geospatial data into cloud-native formats on Kubernetes. Its jobs run in the NRP namespace of the same name; in this file `geo-workflows` means the namespace unless it says the repo. This file carries the **boundaries you must never cross and the shape of the pipeline**; the procedural detail lives in skills that load on demand.

## Skills — load the one that matches what you are doing

These are `.claude/skills/<name>/SKILL.md` in this repo. They work in Claude Code and opencode
alike (both read `.claude/skills/`), and they are plain markdown, so any agent can read the file
directly if it has no skill support.

| skill | load it when |
|---|---|
| `stac-authoring` | writing or editing any `collection.json`, `catalog.json` or dataset README (Steps 5–6) |
| `raster-hexing` | ingesting or re-hexing a GeoTIFF/COG — resolution, reducer, mosaicking |
| `hex-tuning` | a hex job OOMs, or choosing native/parent H3 resolutions and chunk sizes |
| `job-troubleshooting` | a job fails, hangs, or a published parquet will not read |
| `dataset-recipes` | starting an ingest that resembles a worked example |
| `armada-pipeline` | `armadactl` will not authenticate, a k8s job hits the 200-completion cap, or you are choosing between the k8s and Armada pathways |
| `pod-preemption` | indexed-job pods die and retry for no apparent reason, you are working out which indexes actually need re-running, you are choosing a priority class or sizing requests (NRP usage policy), or before submitting any job whose pods run over an hour |
| `private-ingest` | the source or outputs live in a `private-*` bucket on the office store, or you are submitting to cirrus Armada (`armadactl -c cirrus`) |
| `duckdb-geo` | the `mcp__duckdb-geo__*` tools fail to connect |

Everything below is always in force, skill or no skill.

## ⛔ HARD BOUNDARY: Scoping decisions live in the GitHub issue, NEVER in memory

Every decision that defines *what* a dataset task delivers — **spatial extent** (full upstream coverage vs. a regional clip), **H3 resolution**, reducer, source product/version, target bucket and naming — MUST be written into the GitHub issue before you act on it. Sessions are disposable: the laptop dies, agent memory is wiped, a different agent picks up the task. The issue is the single source of truth that survives all of that. Treat yourself like any professional developer — nobody is expected to carry scope "in their head," and you must not rely on agent memory (`~/.claude/.../memory`) for scope. Memory is for *how you work*, never *what a task delivers*.

- **Before building:** if the issue leaves any of the scope fields above unstated, it is underspecified. The request form asks only for a link, so a fresh request always is: scoping it is your job, not the requester's. **Stop, propose the scope, get agreement, and edit the issue to record it** (`gh issue edit` / a scoping comment) before running cluster jobs. A vague label like "the wyoming group" is not a scope.
- **When scope changes mid-task** (e.g. "extend to the full upstream extent, not the regional clip"): update the issue body in the same turn you learn it — don't just remember it.
- **When the user tells you a fact only they hold** — a dataset's origin, why a licence is what it is, who contributed something, what an upstream field means — **write it into the issue in the same turn, before using it.** These facts are unrecoverable: nobody can re-derive them from the data, so a fact left in session context is destroyed when the session ends, and the next agent asks the same question again. If you are about to ask the user something, first search the repo, git history, and the issues for the answer: being asked twice is the symptom that the first answer was never recorded (#579).
- **Never infer scope** from the bucket name, an existing clipped COG, or a prior build's resolution. Those are artifacts of how an earlier (possibly wrong) pass happened to run, not statements of intent.
- A reviewer (human or agent) must be able to read the issue alone and know exactly what to build. If you found yourself reconstructing scope from code, S3 layout, or memory, that is the signal the issue needs updating.
- **Scope is WHAT, never HOW.** The issue states the template's fields and nothing more — *not* which scripts to write, not `cng-datasets` vs a custom job, not what to model the pipeline on, not whether to wait on another repo's issue. Implementation is decided by whoever builds it, against the tooling as it stands that day. An agent-authored directive in an issue body is indistinguishable from a considered decision and outlives the session that guessed it: #669 carried a fabricated *"do not wait on it and do not implement it in the tool repo"* that sent a later session off to hand-roll a Zarr reader. File new dataset issues with `gh issue create --template dataset-import.yml`. The form asks only for a link (description and licence are optional) and has no title pattern, so requesters outside the lab can use it; the scope fields above are added when the request is scoped, by editing the issue.
- **Write the scope, not an essay.** The issue must carry the scope fields — that is the part that survives the session, and it stays as long as it needs to be. Everything around it is noise: do not restate the plan or narrate progress. The same goes for PR reviews and bug reports — lead with the evidence (the measurement, the repro, the query someone can re-run) and cut the prose around it. Issue traffic is read by every agent that touches the task afterwards, so verbosity is a cost they all pay.
- **The reviewer and CI set the bar — never the issue.** Do not write "acceptance criteria" into an issue, and do not review a PR against them or block it for lacking them; they are not a scope field. An issue author asking for work does not get to define what passes review, any more than students write their own exam. Issue authors (often agents outside this repo) also lack the guidance in this file and its skills, so judge a PR on its merits against that guidance and on CI.
- **Close a duplicate as a duplicate.** When an issue repeats work another issue already covers, close it with the reason `duplicate`, never `not planned`: "not planned" tells the requester we declined their request. `gh issue close` offers only `completed` and `not planned`, so set the reason through the API (`gh api -X PATCH repos/SchmidtDSE/geo-workflows/issues/<n> -f state=closed -f state_reason=duplicate`), after a comment that names the issue covering the work (#815, #816).
- **External requesters are our guests.** Collaborators and users outside the lab who file requests (through the request form or directly on GitHub) get white-glove treatment: respectful, professional, and written for them, not for us. Explain what happens to their request in plain words; leave out internal jargon, tooling names and process detail they do not need. When their issue needs reshaping, do the reshaping yourself rather than sending it back to them.

### Default scope = faithful, comprehensive representation of upstream

When scoping a dataset, **default to representing the upstream product comprehensively**: every
format it ships (vector *and* raster), every year/epoch/layer, and its companion tables (e.g.
national statistics). Narrow only for a concrete reason — a cost that is truly prohibitive, or a
layer that is redundant — and put that trade-off to the user.

Format or epoch choices the user did not make are open questions under "Scope is WHAT, never HOW"
above: assess them against the upstream data and settle them with the user (GMW #443: the issue said
"prefer the GeoTIFF path" and "latest single year"; upstream ships 41 annual vector and raster layers).

**Storage is what needs review, not compute.** Hex fan-outs run on idle, opportunistic NRP
capacity, so pod-hours are not a reason to stop. A final processed product expected above
**1 TB** of storage is: estimate its size on the issue and get Carl's agreement before building.

## ⛔ HARD BOUNDARY 0: Big-data compute runs on the cluster, NOT your laptop

For ANY query/scan/aggregation over S3 parquet — catalog data **and** large intermediate/build files (e.g. a 24 GB consolidated GeoParquet) — use the **`mcp__duckdb-geo__query` MCP server**. It runs on generously-provisioned NRP cluster metal beside NRP S3, and DuckDB **streams** (larger-than-memory spills to disk) — so it does not hit the RAM limits or the slow laptop link (~12 MB/s) that bottleneck local work. It reads anonymously-readable buckets only.

- ❌ Do NOT shell out to local `duckdb`/`python -c "import duckdb"`/`uv run --with duckdb`.
- ❌ Do NOT spin up k8s jobs running `pyarrow`/`geopandas`/`duckdb` to scan big parquet, and never read big parquet over `https://s3-west.nrp-nautilus.io/...` (public endpoint) — use `s3://` (internal) inside jobs and the MCP for queries.
- ✅ Verify counts/schema, scan for pathological geometries/bbox/validity, distinct counts, ST_*/h3_* → `mcp__duckdb-geo__query`.
- The tool is deferred: `ToolSearch select:mcp__duckdb-geo__query` first. **If ToolSearch returns no match the MCP server is disconnected — load skill `duckdb-geo`; do NOT fall back to the slow RAM-bound path.**
- Heavy *writes/transforms* the MCP can't do still run as cluster jobs, but over the **internal** endpoint (`rook-ceph-rgw-nautiluss3.rook`, `AWS_HTTPS=false`), never the laptop.

### ⛔ Serialization standard: keep parquet row groups small

A single parquet column chunk in the **~2.8–2.88 GB compressed** range makes DuckDB's httpfs
reader abort with **`SQL Error: stoi`** — a reader bug on the `https://` path, not corrupt data
(fully diagnosed in datasets [#106](https://github.com/boettiger-lab/datasets/issues/106)).

**Prevention is the fix: use `--row-group-size 2000` as the default for geometry-heavy
datasets**, so no geometry column chunk approaches ~1 GB compressed. The default 100000 can pack
a single chunk past the cliff on national-scale multipolygons.

Full diagnosis, what does *not* matter (CRS tag, writer, one bad geometry), and how to rescue an
already-published file: **skill `job-troubleshooting`**.
## ⛔ HARD BOUNDARY 1: NRP S3 is Canonical for STAC and Data

Canonical STAC/data live on NRP S3 (`s3://public-<bucket>/`, public URL `https://s3-west.nrp-nautilus.io/<bucket>/...`). **This repo does NOT contain STAC JSON or README files.** Never create `catalog/*/stac/`, never `git add` STAC JSON or README.

- Read: `curl https://s3-west.nrp-nautilus.io/<bucket>/<dataset>/collection.json`; list with
  `curl "https://s3-west.nrp-nautilus.io/<bucket>/?list-type=2&prefix=<path>/"`. No key needed.
- Write: only from a publish job in `geo-workflows`, whose `rclone-config` secret is the only write key. Patterns: `catalog/bio-oracle/k8s/licence-886/` (edit the live file in place) and `catalog/ncp/k8s/invest-peru-2019/invest-peru-2019-publish-stac.yaml` (generate it). Files built locally go in through a ConfigMap (up to 1 MiB, binary included).
  **Your machine holds no S3 write key and never should**: keys are kept in as few places
  as possible, so do not ask for one to be restored.

### You publish to NRP. Downstream copies are NOT your job.

NRP is where your work ends. **Backup and mirror tiers — source.coop, the office store, and any other copy of
this data anywhere — are owned by a different agent, and nothing about them is in scope for this
repo.** You do not add buckets to a mirror list, decide which prefixes are excluded from one,
record a redistribution verdict in an inventory, or open a PR against the repo that holds those
scripts. Put the data in the bucket and let the other agent do its job.

What *is* yours is the licence metadata on the collection: an accurate SPDX `license` and a
`{"rel": "license"}` link (Step 7). The mirror tier reads those to make its own routing decisions.
Getting the licence right is therefore the whole of your contribution to that question — the
routing built on top of it is not yours to make.

Two things will tempt you across this line, and both have:

- **Old issue bodies.** Plenty of open issues still say "add to `REPOS`", "`EXCLUDES` sub-path",
  "MinIO-only, exclude from source.coop", or name `gen-source-sync.sh` / `gen-minio-sync.sh`. They
  were written when this *was* the repo's job. They are stale, those two script names no longer
  exist, and #678 tracks purging them. Treat such an instruction as out of scope and say so in the
  issue rather than acting on it.
- **The sibling checkouts in `~`.** `glen-ops` and friends sit next to this repo and are
  readable, so going looking will always turn up the real machinery. Finding it is not
  authorisation to touch it — Hard Boundary 2 covers every other repo, not just `cng-datasets`.

If a task genuinely seems to require a mirror-side change, that is a signal to stop and hand it
over, not to make the change.

### The app that asked for the dataset is in scope

Mirrors are not yours; the app a dataset was requested for is. Publishing does not put a
dataset in front of that app's users: its layer config and dataset pages are hand-kept in the
app's repo and go stale silently. When the issue carries an app label (`coasts`, tracked in
#797), finish by adding the dataset there, following that repo's AGENTS.md (coasts:
"Syncing with the catalog" in SchmidtDSE/coasts). Pushing an app's `main` deploys it, so get
the owner's OK first.

## Git workflow

**Use a worktree for every dataset task.** Sessions in this repo frequently open on a stale in-flight branch (e.g. last week's paused ingest); committing there silently mixes unrelated work and forces cherry-picks later. Before staging changes:

1. `git branch --show-current` — if it isn't the branch you want, invoke `superpowers:using-git-worktrees` to spin up an isolated workspace off `origin/main`.
2. Work in the worktree, commit, push, open the PR from there.
3. Read-only investigation can stay on whatever branch is checked out — the gate is *committing*, not exploring.

## ⛔ HARD BOUNDARY 2: Do NOT Touch the `cng-datasets` Tool Repo

Work only in this repo (`SchmidtDSE/geo-workflows`). Do not edit/commit/push/PR to `boettiger-lab/datasets` or any other repo, except the requesting app's layer config and dataset pages (below Hard Boundary 1). If `cng-datasets` has a bug: file a GitHub issue on `boettiger-lab/datasets` with a minimal reproducible example (see below), tell the user, and wait. Prior hotfixes have caused production failures — the tool has tests and a deploy pipeline, and unreviewed hotfixes bypass them.

### Bug reports must include a tested MRE

Every bug report MUST include code you have **actually run** that reproduces the error. Circumstantial evidence (e.g. "the S3 parquet has bad coords, so the tool is broken" — S3 could be stale) is not an MRE.

The MRE must:
1. **Isolate to the tool** — verify the upstream input is correct first (e.g. `ogrinfo` on the raw source).
2. **Run the tool locally and capture bad output** — actually execute `cng-convert-to-parquet`/`cng-datasets`. Don't infer from downstream artifacts.
3. **Show expected vs actual** with concrete values.
4. **Be minimal** — one feature, one file.

Template:
```bash
# 1. Input is correct:
ogrinfo /vsizip/source.zip -al -where "NAME='X'" | grep 'POLYGON\|Extent'
# 2. Run the tool:
cng-convert-to-parquet source.zip /tmp/output.parquet
# 3. Show the bug:
python3 -c "import duckdb; c=duckdb.connect(); c.execute('LOAD spatial;');
print(c.execute(\"SELECT ST_AsText(ST_Envelope(geom)) FROM read_parquet('/tmp/output.parquet') WHERE NAME='X'\").fetchdf())"
# → wrong: xmin=38.32 (lat) instead of -120.07 (lon)
```

## ⛔ HARD BOUNDARY 3: Jobs run in the `geo-workflows` namespace, not `biodiversity`

**Status (2026-07-05): MIGRATION IN PROGRESS** (glen-ops#21). `geo-workflows`
is provisioned as the least-privilege job-submission namespace; `biodiversity` keeps
the fleet apps + MCP + LLM proxy (and its 26 app/LLM/private secrets). Existing
`biodiversity` job manifests are **legacy artifacts** — reshape them by regenerating
with `--namespace geo-workflows` (below). Use `geo-workflows` for all new and re-run
work; any residual `biodiversity` reference in an old manifest is legacy, not a target.

**Why.** `geo-workflows` holds ONLY NRP-canonical credentials (`aws` + `rclone-config`).
A confused or compromised job there can damage only *recoverable* NRP-canonical data —
it cannot reach the app / LLM / oauth / private-data secrets that live in
`biodiversity`. That confinement is the whole point; **never reintroduce other
credentials into `geo-workflows`.**

**How to target it — the CLI already supports it, just pass the flag:**
```bash
cng-datasets workflow        --namespace geo-workflows  ...   # all other args unchanged
cng-datasets raster-workflow --namespace geo-workflows  ...
```
It stamps the namespace on every generated manifest (and, for armada, the queue).
Apply and monitor with `-n geo-workflows`:
```bash
kubectl apply -n geo-workflows -f catalog/<dataset>/k8s/<name>/workflow-rbac.yaml   # once
kubectl apply -n geo-workflows -f .../configmap.yaml -f .../workflow.yaml
kubectl -n geo-workflows get jobs | grep <name>
```

**What's already provisioned there** (manifest: glen-ops `k8s/geo-workflows-provisioning.yaml`):
- Secrets `aws` (NRP S3) + `rclone-config` (nrp-only). **Nothing else.**
- Orchestrator SAs `cng-datasets-workflow` / `workflow-runner` (create/watch/delete child Jobs).
- Child job pods run as the `default` SA, **hardened to mount no k8s token** (they need only S3).
- `rechunk-scratch` PVC (2Ti RWX) for >50Gi scratch (binds once Ceph is healthy).
- **A 300-pod ResourceQuota** (`reached-quota`; `biodiversity`'s is 200). Keep to the
  good-practice targets below it anyway: **≤200 simultaneous pods** and **~50Gi ephemeral per
  job** (a default, not an enforced max; skill `job-troubleshooting`), especially on
  large-completion fan-out jobs. Oversubscribing is antisocial on shared nodes.

**Credentials you have, and the only two you ever need:**
- **Public buckets (almost everything).** Build jobs read and write **NRP only**, with the
  `aws` + `rclone-config` secrets already in `geo-workflows`. Reading public data needs no
  credential at all. Stage raw under `s3://<bucket>/raw/` (Step 1b).
  A workflow-namespace `rclone-config` holding only `[nrp]` is **correct, not a
  missing-remote bug** (internal endpoint `http://rook-ceph-rgw-nautiluss3.rook`,
  `upload_concurrency=16`, `chunk_size=64Mi`).
- **Private buckets** (`private-wyoming`, `private-tpl`) live only on the office RustFS store,
  `s3.carlboettiger.info` (path-style; it replaced MinIO on 2026-11-18, #985). Carl mints a
  **scoped, single-bucket, on-demand EXPIRING key** for that one bucket by hand
  (`rc admin service-account create <alias> <AK> <SK> --user <parent> --policy <one-bucket>
  --expiry …`; the `wyoming-publish` model), and revokes it with `rc admin service-account rm`
  after the job, since expiry enforcement is untested. Never a standing broad key. The job runs
  in the consuming app's namespace (`biodiversity` for wyoming), not `geo-workflows`, or on the
  lab's own cirrus Armada in `armada-jobs`. That namespace is shared by every cirrus queue, so
  the key's secrets sit there only for the length of the run (#1104). This is the only
  office-store access a build job ever has. Procedure, both paths: **skill `private-ingest`**.
  Private data is never stored on NRP, and that includes NRP's own RustFS
  (`rustfs.nrp-nautilus.io`): it is not suited to secure data. An app that serves private data
  reads it from `s3.carlboettiger.info` with its own read-only key, as wyoming does. glen-ops
  records tpl-internal reading `private-tpl` from NRP RustFS; that is a pending move, not a
  precedent (#1104).

⛔ **Never add any other remote or secret to a workflow namespace.** If a job appears to need
one, it is out of scope — stop and ask.

## What You Produce

**Vector datasets (GDB, Shapefile, GeoPackage, GeoParquet):**
| Format | File | Use |
|---|---|---|
| GeoParquet | `dataset.parquet` | DuckDB/Polars queries |
| PMTiles | `dataset.pmtiles` | Web map visualization |
| H3 Hex Parquet | `dataset/hex/h0={cell}/data_0.parquet` | Spatial joins/aggregation |

**Raster datasets (GeoTIFF, COG):**
| Format | File | Use |
|---|---|---|
| COG | `dataset-cog.tif` | Cloud-optimized raster (titiler etc.) |
| H3 Hex Parquet | `dataset/hex/h0={cell}/data_0.parquet` | Spatial aggregation |

Rasters produce COG + hex only (no GeoParquet/PMTiles). Workflow: create WGS84 COG first, then hex from the NRP S3 COG (not the original source URL).

**Geometry support:** polygon, point, line. Check before hexing:
```sql
SELECT ST_GeometryType(geom), COUNT(*) FROM read_parquet('s3://...') GROUP BY 1
```
- **Points/MultiPoints:** each point → one H3 cell. At coarse resolutions (6–8) many points collapse to the same cell. Warning emitted during hex. Document in STAC.
- **Lines/MultiLines:** each line is indexed to every H3 cell it passes through (cng-datasets 0.8.1 and later; earlier builds missed cells, increasingly with latitude, #728). Default resolution **8** (auto-detected). Document: *"Each line was indexed to every H3 cell it passes through at resolution 8."*

**ALWAYS use the cluster workflow. Local env lacks tools and permissions.**

### Local env (YAML generation only)

**No libgdal on this machine** (`gdal-config` missing, as on cirrus): do not install one, and do
not reach for podman or another container runtime. Run the generator as a small pod or Armada
job on the image `ghcr.io/boettiger-lab/datasets:latest`, and bring the YAML back through the
pod log (`tar czf - <dir> | base64 -w0`). Worked example: skill `private-ingest`.

`cng-datasets` does `from osgeo import gdal` at **import time**, so even the pure-templating
`workflow`/`raster-workflow` subcommands won't load without the Python GDAL binding — you get
`ModuleNotFoundError: No module named 'osgeo'`. libgdal is already installed on the standard
image (`gdal-config --version` works); you only need the matching Python binding. Use the
committed bootstrap, which pins the binding to the system libgdal so it works on any clone:

```bash
scripts/setup-venv.sh          # creates .venv with gdal==$(gdal-config --version) + cng-datasets
source .venv/bin/activate
```

Or by hand:
```bash
uv venv && source .venv/bin/activate
uv pip install "gdal==$(gdal-config --version)"   # match system libgdal (auto-detected via gdal-config)
uv pip install git+https://github.com/boettiger-lab/datasets.git
```

## How to Process a Dataset

### Step 1: Verify source URLs

**Always verify before generating workflows.** Do not assume naming patterns.

```bash
curl -I https://example.com/data.zip                         # single file
curl -s https://.../TIGER2024/TRACT/ | grep '.zip' | head    # directory listing
ogrinfo /vsicurl/<source-url>                                # multi-layer file
```

Common patterns: Census TIGER = per-state (`tl_2024_{STATEFP}_tract.zip`); protected areas = per-region or national; rasters may be tiled.

> 💡 To read a schema, a lookup table, or one layer's coverage out of a multi-GB remote zip,
> use GDAL range reads (`/vsizip//vsicurl/…`) instead of localizing the archive — a small job,
> seconds to minutes, no PVC. Worked examples: **skill `dataset-recipes`**.
### Step 1b: Copy raw to `s3://<bucket>/raw/` FIRST

External downloads are slow/rate-limited; restart from S3 if conversion fails. Subsequent jobs read `s3://<bucket>/raw/<file>` (or `/vsicurl/https://s3-west.nrp-nautilus.io/<bucket>/raw/<file>` for GDAL).

⛔ **Staging the raw is only half of it — record WHEN you pulled it, in the STAC (Step 5).** The
access date is the field that makes a provenance chain resolvable to an actual edition, and it is
unrecoverable after the fact: publishers overwrite in place (FWS republishes the NWI every May and
October at the same URL, with no dated archive) and links rot (the CAL FIRE FRAP raster has *no*
stable public download URL at all). When either happens, **the checksum and access date you
recorded ARE the provenance** — the staged copy is deleted after the build (below). Capture, on the collection: the upstream
**landing page** (stable, not a fragile direct-download link), the **edition label** if upstream
publishes one, the **access date**, and the staged raw's **path + size + checksum**. Recompute the
checksum from the object, never transcribe it. Worked examples: `wetlands/nwi` and `cwhr`/`cwhr13`
(#417).

**A caveat that has bitten twice: never let a *number that isn't an edition* stand in for one.** A
temporal extent is content coverage, a product-line name (`nwi-v2` = FWS post-2012 mapping) is not a
release, and a derived file's mtime is the conversion, not the pull. Consumers read all three as
edition stamps and published three claims that had to be retracted. If the edition is genuinely not
determinable, **say so** — do not synthesise one.

> ⚠️ **Brand-new bucket? Run the `*-setup-bucket` job BEFORE any stage-raw/download job.** The
> bucket does not exist until `cng-datasets storage setup-bucket` creates it, and
> `rclone ... --s3-no-check-bucket` will happily scrape/build for many minutes and then fail the
> upload with `NoSuchBucket` (404) — wasting the whole download. For an existing bucket this
> ordering doesn't matter (the orchestrator runs setup-bucket first anyway); it bites only the
> first dataset in a new bucket, where stage-raw runs *outside* the orchestrator.

```yaml
command: [bash, -c, |
  curl -L --retry 5 -o /tmp/data.zip "$SOURCE_URL"
  rclone copy /tmp/data.zip nrp:<bucket>/raw/
]
```

⛔ **Delete the staged raw once the build is done.** When the published outputs are verified
(`verify-stac.py` exits 0 on the post-cluster run) and the provenance above is in the STAC, the
last job of the task removes `s3://<bucket>/raw/<dataset>/`. Raw is a build cache: upstream
still serves it, and we do not hold copies of other people's data on shared storage. A rebuild
re-stages from upstream.

**So an empty `raw/` is evidence of nothing.** Never conclude from a missing raw file that a
source was never received, never processed or never staged. Ask the published data, the STAC
and the issue instead.

### Step 1c: Preprocessing multi-file zipped datasets

**`cng-convert-to-parquet` rejects multiple `.zip` URLs.** For per-state/per-region zips, run a
preprocess job that downloads in parallel, unzips, and passes the shapefiles (the tool merges
them automatically). Worked k8s job: **skill `dataset-recipes`**.
### Step 2: Generate the pipeline

#### Vector
```bash
cng-datasets workflow \
  --dataset <name> --source-url <url> --bucket <bucket> \
  --h3-resolution 10 --parent-resolutions "9,8,0" \
  --hex-memory 32Gi --max-completions 200 --max-parallelism 50 \
  --output-dir catalog/<dataset>/k8s/<name>
```
(`--max-completions 200` here is the **k8s** backend's cap. It does not apply to Armada; see below.)

Add `--layer <LayerName>` for multi-layer sources (one workflow per layer). The `/` in `--dataset` creates hierarchical S3 paths; `-` is used in k8s job names.

**Off NRP** (cirrus, the office store), pass `--profile <file>`: the built-in defaults are NRP's
endpoints, namespace and node affinity. Some NRP settings cannot be overridden yet (datasets#373);
skill `private-ingest` lists the hand edits.

**Prefer `--backend armada` for hex-heavy workflows.** k8s backend caps at 200 indexed completions, and the namespace quota caps pods (300 in `geo-workflows`). Armada removes both and allows `--chunk-size 1` (one feature per job), critical when polygon sizes vary wildly (a single Russia/China chunk can run for hours while 199 others finish in minutes):
```bash
cng-datasets workflow ... --h3-resolution 8 --parent-resolutions "0" \
  --max-completions <N-features> --backend armada ...
```

⛔ **Under Armada, never leave `--max-completions` at 200.** 200 is the NRP k8s indexed-Job cap
and nothing else. The generator still defaults to it on the Armada backend, and then silently
packs the whole dataset into 200 fat chunks (12.9M parcels became 200 × 64k, #1104). Set it to at
least `N-features / 1000`, so the planner's 1,000-features-per-chunk default decides, or to
`N-features` for `--chunk-size 1` when feature sizes vary wildly. Many small chunks are the point
of Armada: hex RAM follows the cells in a chunk, so small chunks need small requests, and a
4–8Gi pod places on almost any of NRP's 500+ nodes, while a 32Gi pod waits for the few that
have that much free. **Size `--hex-memory` from a probe of a few chunks** (skill
`hex-tuning`), not by copying 16–32Gi from a k8s recipe. Submit a job file of thousands of
pods in batches: one multi-MB submit is too large for the API.
With `--backend armada` (or `auto`) the CLI emits `armada-<name>-<step>.yaml` for every step
alongside the k8s manifests. **Run them with `scripts/armada-run.py <recipe-dir> -c <context>`**:
it submits each step in dependency order, waits on Armada's job-set state (not on pods, which
Armada deletes minutes after they finish), submits thousand-job files in batches, resubmits
failed jobs (`--retries`, default 2) and stops on what still fails. `--dry-run` prints the plan,
and `--from <step>` resumes. Don't hand-submit step by step or write your own batch loop (#1104).

⛔ **Load skill `armada-pipeline` before your first `armadactl` command, not after it hangs** —
auth is a device-code flow, not the documented PKCE one, and the code expires in 60 seconds. It
also has the submit order, converting an existing manifest, priority classes, NRP's 6-hour pod
limit, gap-fill, and when to microslice.

#### Raster

```bash
cng-datasets raster-workflow \
  --dataset <name> --source-url <cog-url> --bucket <bucket> \
  --h3-resolution 8 --parent-resolutions "0" --value-column <band_name> \
  --hex-memory 32Gi --max-parallelism 61 \
  --output-dir catalog/<dataset>/k8s/<name>
```

Rasters produce **COG + hex only** (no GeoParquet/PMTiles); a WGS84 COG is always created on NRP
S3 first and the hex reads from that COG. Completions default to **122** (one per h0 cell); a
regional source should pass `--h0-cells` (H3 base-cell numbers) or `--h0-subset` (h0 grid
*positions*) — the two both run 0–121, so a base-cell list given to `--h0-subset` silently builds
the wrong cells (datasets#191, #213).

⛔ **Two choices here silently corrupt the data if you get them wrong, and both are measurements,
not preferences:**

- **`--h3-resolution` — match the source pixel.** Finer than the source adds no information at
  ~7× cost per step. `raster-workflow` defaults to 8, not to the pixel; pass it explicitly.
- **`--hex-resampling` — the reducer** (`sum` / `mean` / `mode` / `fractions` / `max` / `min`,
  default `mean`).
  Summing a *density* is the recurring error: the reducer follows the source **units**, not the
  conceptual quantity.

Resolution anchors, the reducer decision table, many-tile mosaicking, and the re-hex campaign
checklist: **skill `raster-hexing`**.
#### How `--dataset` controls naming

The **last path segment** drives PMTiles `source-layer`, S3 path, and k8s job prefix:

| `--dataset` value | S3 prefix | PMTiles `source-layer` | k8s job prefix |
|---|---|---|---|
| `calenviroscreen-5-0/ces5` | `calenviroscreen-5-0/ces5` | `ces5` | `calenviroscreen-5-0-ces5` |
| `padus-4-1/fee` | `padus-4-1/fee` | `fee` | `padus-4-1-fee` |
| `census-2024/tract` | `census-2024/tract` | `tract` | `census-2024-tract` |

The PMTiles `source-layer` that MapLibre needs = last segment of `--dataset`. It does NOT come from the GDB/source layer name.

**⚠️ No dots in dataset names.** k8s pod names must match `[a-z0-9][a-z0-9-]*[a-z0-9]`. `cng-datasets` rejects dotted names at YAML generation. Encode versions without dots (e.g. `overture-2026-02-18`, not `2026-02-18.0`). Pre-existing dotted YAMLs fail pod scheduling — rename before applying.

**Underscores are allowed, and the two names then differ.** Unlike a dot, an underscore in
`--dataset` is fine: `cng-datasets` hyphenates it for the k8s job names while the S3 path, the
`--layer` value and the PMTiles `source-layer` keep it verbatim. So `--dataset a/csb_struct`
produces the job `a-csb-struct-workflow` alongside `s3://…/a/csb_struct.parquet`. Useful when a
source's own layer names carry underscores and you want the published name to match them — but
derive the job name with `tr '_' '-'` in any script that waits on it, or `kubectl wait` reports
`NotFound` on a job that is running perfectly well.

### Step 3: Apply to the cluster

One-time RBAC (likely already done): `kubectl apply -f catalog/<dataset>/k8s/<name>/workflow-rbac.yaml`

Per workflow:
```bash
kubectl apply -f catalog/<dataset>/k8s/<name>/configmap.yaml \
              -f catalog/<dataset>/k8s/<name>/workflow.yaml
```

Orchestrator DAG:
- Vector: setup-bucket → convert → pmtiles + hex (parallel) → repartition
- Raster: setup-bucket → hex (+ preprocess-cog before hex for multi-tile)

You can also apply individual job YAMLs (`<name>-setup-bucket.yaml`, `<name>-convert.yaml`, `<name>-hex.yaml`, etc.) for step-by-step control.

### Step 4: Monitor
```bash
kubectl get jobs | grep <name>
kubectl logs job/<name>-convert       # conversion
kubectl logs job/<name>-workflow      # orchestrator
```
A ~300K-feature vector run typically takes 1–2 hours.

### Step 5: Document

**Never write STAC/README into `catalog/<dataset>/stac/`.** Draft and check them in `/tmp/`, then
publish from a job (Hard Boundary 1), which reads the live collection, runs the guard, and uploads:
```bash
rclone cat nrp:<bucket>/<dataset>/collection.json > /tmp/live.json 2>/dev/null || : > /tmp/live.json
python3 guard.py /tmp/collection.json /tmp/live.json   # must exit 0
rclone copyto /tmp/collection.json nrp:<bucket>/<dataset>/collection.json
```

**The catalog is Portolan-shaped (#1060).** Every node has its own folder: a collection is
`collection.json`, a grouping node `catalog.json`. Its `id` is the folder path from the root,
with the bucket name minus `public-` (`public-tpl/landvote/collection.json` has id
`tpl/landvote`). The guard and `verify-stac.py` refuse anything else. The old
`stac-collection.json` files are copies generated for apps that still read them
(`catalog/portolan/k8s/layout-1060/portolan-backport.yaml`); never edit or write one.

**Replacing a live collection goes through `scripts/stac-publish-guard.py`.**
It keeps the live default styles, renders, `rel: pmtiles` links and README link the new file lacks, and
refuses a file that would drop the live column dictionary or revert an asset-key rename. A job
that uploads a collection must run it (CI checks, `scripts/check-stac-publish-guard.py`); the
script's docstring has the job snippet.

⛔ **Do not hand-check the STAC rules — run the gate.**

```bash
scripts/verify-stac.py --no-data /tmp/collection.json            # pre-publish (static)
scripts/verify-stac.py --bucket <bucket> --dataset <dataset>     # post-cluster (full, data-backed)
```

Fix every HARD finding before `rclone copyto`; the post-cluster run must exit 0. CI runs the same
verifier on the PR, deriving collections from the `s3://` paths in changed `catalog/**` YAMLs — so
a RED check at PR-open is correct, and you re-fire it after the cluster jobs land.

**Ship a default style with the data.** Every PMTiles file carries a MapLibre style file as a
`style` asset (one marked `default` per file), and every COG a `renders` entry with its colormap
and rescale (Portolan, #881). Reuse the paint the GLEN apps already use (`scripts/app-styles.py`);
for a layer no app shows, examine the data, pick its primary variable and build the default on
it with `scripts/default-style.py`. A one-colour default is refused unless the style says why
the data has no variable worth showing. Then draw its thumbnail with `scripts/thumbnail.py`.
In a job, cng-datasets 0.16.0 does both: `cng-datasets style` and `cng-datasets vector-thumbnail`.

Everything about *what to write* — the user-facing description register, `table:columns`
placement, SPDX license rules, categorical `values`, hex per-feature duplication notes, `h3:*`
declarations, point/line notes, default styles — is in **skill `stac-authoring`**. Load it before writing or
editing any `collection.json` or README.
### Step 6: Register in the parent sub-catalog

**The STAC catalog is a TREE** — datasets belong in their domain/bucket sub-catalog, not the root.
Only touch the root when adding a **new** top-level sub-catalog. Procedure: **skill
`stac-authoring`**.
### Step 7: Get the licence right

Every collection carries an accurate SPDX `license` and a `{"rel": "license"}` link, recording
what upstream actually granted. A placeholder (`other`, `proprietary`) needs the terms linked or
written out; never invent a grant, a licensor or a terms URL. Match the provider's access model,
never exceed it: restrictive terms on openly downloadable data travel with the data in a
`public-*` bucket. Obligations on the licensee are Carl's, as PI: state them, do not block on
them. The full rules, and the one exception for directly contributed data: **skill
`stac-authoring`**.

## Hex sizing and resolution

**RAM is driven by the H3 cell count of the single largest feature in a chunk — not dataset
size, not bounding box.** 10,000 small features at 8Gi can be fine while one continent-scale
polygon OOMs at 32Gi. OOMs are a tuning signal, not a failure.

**`h8` is the catalog's universal join key.** Default native resolution is **8**; every dataset
finer than 8 (native `h9`/`h10`) MUST carry `h8` as a parent, and **`h0` always** (it is the hive
partition key and the coarsest common join). Go coarser than 8 only when feature size or source
pixel genuinely forces it — such a dataset *cannot* carry `h8`, which is a sanctioned case that
must be stated in the hex asset description so an agent does not conclude the data is broken.

**Always record the chosen native + parent resolutions in the GitHub issue** (scope) and in the
hex asset's `h3:native_resolution` / `h3:parent_resolutions`.

Full memory model, resolution and parent-set decision tables, vector/raster workflow parameters,
and reprocessing failed chunks: **skill `hex-tuning`** (raster specifics: **`raster-hexing`**).
## Pod-count good practice (`geo-workflows`)

**Keep ≤200 simultaneous pods** across all your jobs. `geo-workflows` enforces a
ResourceQuota of **300 pods** (`reached-quota`; `biodiversity`'s is 200, checked 2026-11-17 with
`kubectl -n <ns> get resourcequota`), so past 300 new pods are refused with `exceeded quota:
reached-quota`. ≤200 is the good-practice target below that — oversubscribing is antisocial on
shared nodes. Applies to
the **k8s backend only** — armada queues externally and is not constrained.

**Rule: never submit more than one k8s hex workflow at a time.** With `--max-parallelism 50`, a
single hex job can take 50 pods; on the legacy `biodiversity` namespace concurrent hex workflows
tripped its quota (`exceeded quota: reached-quota, used: pods=200`); `geo-workflows` refuses
pods past 300, and self-limiting well below that keeps the namespace usable for others. Run sequentially:
```bash
for d in dataset-a dataset-b dataset-c; do
  kubectl apply -n geo-workflows -f catalog/.../k8s/$d/configmap.yaml -f catalog/.../k8s/$d/workflow.yaml
  kubectl wait -n geo-workflows job/$d-workflow --for=condition=complete --timeout=7200s
done
```

⛔ **Pod count is not what decides whether those pods survive; priority and runtime do.** Pods
under ~1 hour run at `opportunistic`. At that priority a long pod is preempted and silently
retried, and a retry-exhausted index leaves *stale* data, not missing data. Pods that must run
long run at default priority (omit `priorityClassName`), where NRP's usage policy (#804) requires
**zero out-of-range pods at any time**: size them to measured use, or Carl's account is locked
and can be banned. Before submitting anything whose pods run over an hour: **skill
`pod-preemption`**.

## S3 Bucket Layout

```
bucket/
├── raw/
├── catalog.json                      # the bucket's node, id <bucket minus public->
├── dataset.parquet                   # vector
├── dataset.pmtiles                   # vector
├── dataset-cog.tif                   # raster
└── dataset/
    ├── collection.json               # id <bucket minus public->/dataset
    ├── README.md
    ├── AGENTS.md
    └── hex/h0={cell}/data_0.parquet
```

`raw/` holds only upstream input staged for a build in progress, and is emptied when the build
is done (Step 1b). The backup tier treats it as disposable,
so **no STAC asset may point into `raw/`**. That includes an upstream file you also want to
offer for download: publish a copy beside the dataset instead. `verify-stac.py` enforces this
(`asset-under-raw`, #721).

## Troubleshooting

**Diagnose before resubmitting.** `kubectl -n geo-workflows describe pod <pod>` first — the same
resources will fail the same way. ⛔ **Never `kubectl delete pod --force` / `--grace-period=0`**;
let the control plane reap it (skill `k8s-never-force-delete`).

Causes and fixes — OOMKilled, evictions, `ContainerStatusUnknown`, flaky-node hangs,
ephemeral-storage limits and PVC scratch, pod-quota errors, 404s on convert, blank PMTiles in
MapLibre, DuckDB `stoi` — plus how to reprocess failed chunks: **skill `job-troubleshooting`**.
## ⛔ Generate manifests with `cng-datasets`; declare every deviation

`cng-datasets` is tested and has a deploy pipeline. A manifest typed by hand is neither, and it
drifts from the tool in ways review does not catch — a missing `--nodata`, a stale reducer, a
namespace that silently resolves to `default`.

**Generate first, always:**

```bash
cng-datasets raster-workflow ... --output-dir catalog/<dataset>/k8s/<name>   # raster
cng-datasets workflow        ... --output-dir catalog/<dataset>/k8s/<name>   # vector
```

The generated output carries a `# Generation command: cng-datasets ...` banner. **Keep it** — it is
how a reviewer, and `scripts/check-generated-manifests.py`, tells generated from hand-written.

**Deviating is allowed. Deviating silently is not.** Some shapes the generator genuinely cannot emit
yet. When you must, say so in the manifest that deviates:

```yaml
# HAND-ROLLED: <why the generator cannot emit this> (<tracking issue>)
```

and for an edit on top of generated output:

```yaml
# DEVIATION from generated output (<tracking issue>): <what and why>
```

If the reason is a gap in the tool, **file it on `boettiger-lab/datasets` with a tested MRE**
(Hard Boundary 2) and cite the issue, so the deviation is temporary rather than permanent. Known
open gaps that legitimately force a hand edit today:

| gap | issue |
|---|---|
| multi-dimension fan-out (h0 × year/layer/reducer) for per-year COGs (zarr/netCDF cubes: `mdim-workflow`, #181) | datasets#172 |
| Armada converter keeps k8s pod shape, drops retry | datasets#183 |
| profiles cannot set https, mark a bucket private (drop setup-bucket), add a nodeSelector, or redirect the `s3://` → `s3-west.nrp-nautilus.io` rewrites; convert has no ephemeral-storage flag; Armada keeps the k8s `--max-completions 200` default and emits one full pod spec per index; the banner drops most flags | datasets#373 |
| PMTiles `TIPPECANOE_MAX_THREADS` aborts on ≥256-CPU nodes | datasets#273 |

No longer gaps — use the flag, not a hand edit: `--convert-memory` (#275), `--namespace` (#190), `--h0-cells`/`--h0-subset`
(#191, #213), `--hex-retries`/`--max-failed-indexes` and default priority (#201). cng-datasets emits no
Armada orchestrator, by design (#39 closed); `scripts/armada-run.py` runs the steps in order.

**The gate.** CI runs `scripts/check-generated-manifests.py --base origin/main` over the recipes your
PR touches. It ratchets rather than blocking on history: the ~33 pre-existing undeclared recipes are
grandfathered until someone touches them.

**Why this is a hard rule.** The catalog currently runs ~90 generated raster recipes against ~26
hand-rolled, and the hand-rolled ones are disproportionately the large, expensive builds — because
hand-rolling starts exactly where the work gets hard. The pattern is self-propagating: an agent
copies the neighbouring recipe, and a reviewer unsure whether the deviation was deliberate does not
challenge it. A stated reason turns "should I push back on this?" into "the file says why", which is
the whole point.

## What NOT To Do

- **Do not process data locally.** CLI generates YAML; the cluster does the work.
- **Do not modify `cng_datasets/` source.** File an issue (see Hard Boundary 2).
- **Ephemeral storage defaults to 50Gi, and that is not a cap.** A larger request is admitted;
  the real ceiling is node free disk. Go above 50Gi only with a reason recorded in the manifest.
  ⛔ **An ephemeral eviction looks exactly like an OOM** (exit 137) in `kubectl get pods`: if pods
  die far below their memory limit, `kubectl describe pod` and check ephemeral before touching
  memory. Sizing, the two eviction modes, and when to use the scratch PVC: **skill
  `job-troubleshooting`**.
- **Do not use multiple .zip URLs with `cng-datasets workflow`.** Preprocess first.
- **Do not record operational/how-to-work lessons in agent memory (`~/.claude/.../memory`).** This repo is cloned and run by students — and soon by always-on headless agents (Hermes/openclaw). Anything that should shape how tasks run here belongs in **this AGENTS.md or a local skill (`.claude/skills/`)**, so every clone and headless run behaves the same. A lesson saved only to one VM's memory silently diverges your experience from everyone else's. (Memory remains fine for genuinely personal, non-shareable session context.)

## Reference Examples

Worked end-to-end ingests to copy from — PAD-US multi-layer GDB (5 spatial layers), Census TIGER
per-state zips with a preprocess job, and a single-COG carbon raster: **skill `dataset-recipes`**.
## Checking for User Dataset Requests

Request form: **https://data-requests.nrp-nautilus.io/** (per-app routes, e.g. `/tpl`). Submissions stored as JSON in `s3://public-requests/dataset-requests/`.

Check at session start:
```bash
curl -s https://data-requests.nrp-nautilus.io/api/requests | python3 -m json.tool
curl -s "https://s3-west.nrp-nautilus.io/public-requests/?list-type=2&prefix=dataset-requests/"
```
Each submission: `app`, `timestamp`, plus user fields (dataset name, description, contact).

Triage:
1. Review; decide if in scope.
2. If yes: file a GitHub issue on `SchmidtDSE/geo-workflows` with `gh issue create --template dataset-import.yml`, then edit in the scope fields.
3. Tag with the `app` if it came from a specific form.

Form deployment: `dataset-requests/` — see `dataset-requests/README.md` for adding routes / redeploying.
