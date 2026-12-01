---
name: private-ingest
description: >-
  Run a privately licensed dataset through the vector/hex pipeline on the lab's own cirrus
  cluster and office RustFS store (s3.carlboettiger.info) without exposing it: the scoped,
  expiring key Carl mints, where its secrets go, generating with a private profile and
  --backend armada, the edits the generator cannot make yet, and revoking afterwards. Use when the
  source or the outputs live in a private-* bucket, or when submitting to cirrus Armada
  (`armadactl -c cirrus`) instead of NRP.
---

# Private ingest on cirrus

Worked example: `catalog/parcels/k8s/regrid-ca/` (#1104, Regrid CA parcels). Older k8s-only
example: `catalog/wyoming/k8s/gye-parcels/`.

Private data never touches NRP or a `public-*` bucket. Everything runs on cirrus, reading
and writing the office store over its authenticated `s3://` path.

## Do not run anything locally

Cirrus has no system GDAL, so `scripts/setup-venv.sh` fails. Do not reach for podman or a local
venv: run even the generator as a small Armada job and bring its output back through the pod
log (`tar czf - catalog | base64 -w0`, then decode it locally). Listing the bucket and
`ogrinfo -so` on the source are Armada jobs too. GDAL reads a FileGDB in place over
`/vsis3/` when given `AWS_S3_ENDPOINT=s3.carlboettiger.info`, `AWS_HTTPS=YES` and
`AWS_VIRTUAL_HOSTING=FALSE`.

## Cirrus Armada facts

- Context `cirrus` (`armadactl -c cirrus ...`), queue = your GitHub login, namespace
  **`armada-jobs`** (required). Login: `armada-dex-token > /dev/null` on its own first.
- Priority classes: `armada-default` / `armada-preemptible` / `armada-resilient`. There is
  no `opportunistic`, so pass `--priority-class ''`.
- Armada matches only `kubernetes.io/arch`, `kubernetes.io/hostname` and
  `nvidia.com/gpu.product`. Every cirrus node carries `pci-10de.present`, so the NRP
  `gpu-avoid` affinity makes a pod wait forever: pass `--node-affinity none`.
- The nimbus nodes are arm64 GB10s, tainted `dedicated` and usually serving vLLM, so they add no
  capacity. The `datasets` image has an arm64 build since datasets#374, but no pipeline step has
  run on one yet: pin `kubernetes.io/arch: amd64` (cirrus, thelio).
- Minimum request is 1 CPU / 1Gi.
- **Pod slots, not CPU, cap tiny pods.** Armada counts CPU and memory but not kubelet pod
  slots. At the default `max-pods=110` (cirrus runs ~70 pods of its own) it pinned more 1-CPU pods
  to cirrus than fit, and they sat `Pending` with `0/6 nodes are available: 1 Too many pods`.
  Cirrus has been at `max-pods=250` since 2026-11-30 (#1104), the most its `/24` pod range
  allows. If `Too many pods` returns, compare `.status.allocatable.pods` with the node's active
  pods; it is a cluster setting, not something to throttle around.
- In an armada job file, write `command:` as a block list. A flow list (`[bash, -c, |`) does not parse.

## The key: Carl mints it, you never hold it

The agent has no RustFS admin access and must not look for it (the auto-mode classifier
blocks listing `rustfs` secrets, correctly). Give Carl copy-paste commands. What worked (#1104):

1. A policy JSON: read (`GetBucketLocation`, `ListBucket`, `GetObject`) on the source bucket;
   object read/write/delete + multipart on the output bucket. Delete is needed because
   repartition `--cleanup` removes its temporary chunks. Nothing else.
2. **A dedicated parent user first.** `rc admin service-account create ... --user X` fails with
   `target user not exist` unless X exists, and the following `kubectl create secret` happily
   stores the unregistered key, which then shows up as `InvalidAccessKeyId` in the job. So:
   `rc admin user add <admin> <name>-publish <random>`, `rc admin policy create`,
   `rc admin policy attach ... --user <name>-publish`, then
   `rc admin service-account create <admin> AK SK --user <name>-publish --policy <json> --expiry <ISO>`.
3. Two secrets in `armada-jobs`: `<name>-rw` (`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`) and
   `rclone-config-<name>-rw` (`rclone.conf`, remote **`[nrp]`**, `endpoint =
   https://s3.carlboettiger.info`, `force_path_style = true`).
4. Prove it in a job before building: source lists, output bucket lists, some other private
   bucket gives `AccessDenied`, anonymous `curl .../?list-type=2` gives 403 on both, **and a test
   object can be written and deleted in the output bucket**. Test the write: #1104's first
   convert ran 15 minutes and then failed its upload.

⚠️ **`armada-jobs` is shared by every cirrus Armada queue, and any pod there can mount any
secret in it by name.** Keep the secrets there only for the length of the run. Tell Carl this
explicitly, and say so again if other people have queues by then (`armadactl -c cirrus get queues`).

## Localize or stream?

Pick per node, not per habit. **Stream** (`/vsis3/`, DuckDB `s3://`) on fast networks with little
ephemeral storage, which is NRP's usual shape. **Localize** (one sequential rclone copy, then local
reads) when the node has a slow link but fast, roomy local disk: thelio has 1 Gbit and NVMe with
~7 TB allocatable, and copied the 19 GB GDB in ~3 min (~105 MB/s, line rate). A FileGDB or GPKG
read through format-level random access over a slow link is the worst case. Request ephemeral
storage for whatever you localize (the generator sets none on convert, datasets#373).

## Generating

Write a profile (`--profile path.yaml`) with `s3_endpoint`/`s3_public_endpoint`
`s3.carlboettiger.info`, the two secret names, `rclone_remote: nrp`, `namespace: armada-jobs`.
Then `cng-datasets workflow --profile ... --backend armada --armada-queue <login>
--priority-class '' --node-affinity none ...`. A remote `.gdb` source is localized by the tool
through the `nrp:` rclone remote, which here is the office store, so no preprocess job is needed.

**Chunking.** Pass `--max-completions` of at least `N-features / 1000`. The generator keeps the
k8s default of 200 even on Armada, and would pack 12.9M parcels into 200 × 64k chunks. Small
chunks need small requests: probe a few hex indexes, measure peak RSS, then set `--hex-memory`.
The hex file for thousands of indexes runs to tens of MB: keep it out of git (`.gitignore` it;
it regenerates from the recorded command) and run the recipe with `scripts/armada-run.py`, which
batches the submits.

**Record the full generation command** in the recipe. The configmap banner drops `--profile`,
`--backend`, `--max-completions` and the memory flags.

Edits the generator cannot make yet (all tracked in datasets#373). Keep them in a script beside
the recipe (`patch-private.py` in the worked example), so a regeneration reapplies them, and
declare each one with a `# DEVIATION` header:

- **`AWS_HTTPS: 'true'`**: profiles have no https key and the generator emits `'false'`;
  the office store is https-only.
- **Delete setup-bucket** (both backends) and the k8s `workflow.yaml`, which runs it.
  setup-bucket sets public-read + CORS. Keep `configmap.yaml`: it carries the generator banner.
- **nodeSelector amd64** in every podSpec.
- **`RCLONE_S3_NO_CHECK_BUCKET=true`** in every pod: rclone tries CreateBucket before uploading,
  a scoped key cannot, and every upload fails `AccessDenied` (NRP keys reach every bucket, so
  NRP never hits it).
- **Convert ephemeral storage** big enough for the localized source plus scratch (the
  generator sets none on convert).

## Afterwards

Revoke in the same session the run finishes: `rc admin service-account rm <admin> <AK>`,
`rc admin user remove <admin> <name>-publish`, delete both secrets from `armada-jobs`, then re-run
the listing job and confirm the key is refused. The outputs stay in the private bucket. Private
data gets no STAC entry in any public catalog.

An app that serves the outputs gets a separate, standing **read-only** key on the output bucket
alone (`GetBucketLocation`, `ListBucket`, `GetObject`), under its own parent user, with its
secret in the namespace of the server that reads it, never `armada-jobs`. The app reads only
from `s3.carlboettiger.info`, never a copy on NRP. Serving queries from beside the store (on
cirrus) keeps the large scans off the office uplink; that deployment lives in the k8s repo.
