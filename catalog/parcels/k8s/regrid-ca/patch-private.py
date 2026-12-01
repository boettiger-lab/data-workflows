#!/usr/bin/env python3
# HAND-ROLLED: applies the edits cng-datasets cannot emit yet for a private office-store
# build on cirrus Armada (#1104). Run after every regeneration:
#   python3 patch-private.py <recipe-dir>
# Each edit is a tool gap (boettiger-lab/datasets#373); remove it when cng-datasets grows the option.
import glob, os, re, sys

d = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
HDR = (
    "# DEVIATION from generated output (#1104), applied by patch-private.py:\n"
    "#   - AWS_HTTPS 'true': s3.carlboettiger.info is https-only; profiles have no https key\n"
    "#   - nodeSelector kubernetes.io/arch=amd64: arm64 image (datasets#374) not yet run on a GB10,\n"
    "#     and the GB10s are tainted and serving vLLM\n"
    "#   - setup-bucket removed: it sets public-read + CORS, never on a private bucket\n"
    "#   - RCLONE_S3_NO_CHECK_BUCKET=true: rclone's pre-upload CreateBucket is denied to a scoped key\n"
    "#     (no bucket-create right by design), which failed every upload (datasets#373)\n"
)
CONVERT_EPH = "150Gi"  # 18.9 GiB GDB + its GPKG copy, then GPKG + DuckDB sort spill

# boettiger-lab/datasets#375: convert fails on a FileGDB whose geometry column is not `geom`
# (this one's is `wkb_geometry`). Workaround, verified on a one-feature MRE: localize, write a
# GPKG with GEOMETRY_NAME=geom (doing the tool's own linearize), convert the GPKG.
CONVERT_OLD = """        cng-convert-to-parquet \\
          s3://private-parcels-ca/ReGRID_Nov2026.gdb \\
"""
CONVERT_NEW = """        # DEVIATION (boettiger-lab/datasets#375): the GDB's geometry column is wkb_geometry,
        # which convert's linearize step mishandles. Rename it to geom via a local GPKG.
        rclone copy nrp:private-parcels-ca/ReGRID_Nov2026.gdb /tmp/src/ReGRID_Nov2026.gdb
        ogr2ogr -progress -f GPKG /tmp/src/regrid-ca.gpkg /tmp/src/ReGRID_Nov2026.gdb CA_Parcels \\
          -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=NO -nlt CONVERT_TO_LINEAR -nlt PROMOTE_TO_MULTI \\
          -gt 100000 --config OGR_SQLITE_SYNCHRONOUS OFF
        rm -rf /tmp/src/ReGRID_Nov2026.gdb
        cng-convert-to-parquet \\
          /tmp/src/regrid-ca.gpkg \\
"""

for f in ("workflow.yaml", "workflow-rbac.yaml", "armada-regrid-ca-setup-bucket.yaml",
          *glob.glob(os.path.join(d, "regrid-ca-*.yaml"))):
    p = f if os.path.isabs(f) else os.path.join(d, f)
    if os.path.exists(p):
        os.remove(p)

for p in sorted(glob.glob(os.path.join(d, "armada-*.yaml"))):
    t = open(p).read()
    if t.startswith("# DEVIATION"):
        # Already patched: strip the header and redo, so new edits apply (all are idempotent).
        t = t.split("\nqueue:", 1)[1]
        t = "queue:" + t
    t = t.replace("- name: AWS_HTTPS\n        value: 'false'", "- name: AWS_HTTPS\n        value: 'true'")
    if "RCLONE_S3_NO_CHECK_BUCKET" not in t:
        t = t.replace("      - name: AWS_HTTPS\n", "      - name: RCLONE_S3_NO_CHECK_BUCKET\n        value: 'true'\n      - name: AWS_HTTPS\n")
    if "nodeSelector:" not in t:
        t = t.replace("  podSpec:\n    restartPolicy: Never\n",
                      "  podSpec:\n    restartPolicy: Never\n    nodeSelector:\n      kubernetes.io/arch: amd64\n")
    hdr = HDR
    if p.endswith("-hex.yaml"):
        # Measured (#1104 probe, 9 chunks incl. the 3 heaviest of 12,869): peak 0.55-1.01 GiB,
        # 8-14 s per chunk. Hex comes from --hex-memory 2Gi; the generator has no vector hex CPU flag.
        hdr += ("#   - hex cpu 1 (generator emits 4, no flag): pods run 8-14 s, measured (#1104)\n"
                "#   - imagePullPolicy IfNotPresent: ~12,900 pods should not each query ghcr.io\n"
                "#   - hex generated with --hex-memory 2Gi (measured peak 1.01 GiB); --hex-memory also\n"
                "#     sizes plan/PMTiles pods, so those come from the --hex-memory 16Gi generation\n")
        t = t.replace("          cpu: '4'\n          memory: 2Gi\n", "          cpu: '1'\n          memory: 2Gi\n")
        t = t.replace("imagePullPolicy: Always", "imagePullPolicy: IfNotPresent")
    if p.endswith("-pmtiles-overview.yaml"):
        # The z0-6 overview with all ~185 attributes ran 108 min to ~14%: every low-zoom tile
        # overflowed 500 KB and tippecanoe kept retrying. A parcel is far below a pixel at z0-6
        # (~2.4 km/px at z6), so attributes there are unusable; z7-14 parts keep them all (#1104).
        hdr += "#   - overview carries geometry only (ogr2ogr -select _cng_fid, tippecanoe -X): see #1104\n"
        if "-select _cng_fid" not in t:
            t = t.replace("ogr2ogr -wrapdateline -datelineoffset 15 -f GeoJSONSeq /vsistdout/ /tmp/overview.parquet",
                          "ogr2ogr -wrapdateline -datelineoffset 15 -f GeoJSONSeq -select _cng_fid /vsistdout/ /tmp/overview.parquet")
            t = t.replace("tippecanoe -o /tmp/overview.pmtiles -l $DATASET -r1",
                          "tippecanoe -o /tmp/overview.pmtiles -l $DATASET -X -r1")
        assert "-select _cng_fid" in t and "-X -r1" in t, "overview command changed shape"
    if p.endswith("-convert.yaml"):
        hdr += (f"#   - convert ephemeral-storage {CONVERT_EPH}: the source is localized before converting\n"
                "#   - convert goes via a local GPKG with geometry column geom (datasets#375)\n")
        t = re.sub(r"\n          ephemeral-storage: \S+", "", t)
        for blk in ("requests", "limits"):
            t = t.replace(f"        {blk}:\n          cpu: '4'\n          memory: 32Gi\n",
                          f"        {blk}:\n          cpu: '4'\n          memory: 32Gi\n          ephemeral-storage: {CONVERT_EPH}\n")
        if CONVERT_NEW not in t:
            assert t.count(CONVERT_OLD) == 1, "convert command changed shape; update patch-private.py"
            t = t.replace(CONVERT_OLD, CONVERT_NEW)
    assert "value: 'false'" not in t, p
    open(p, "w").write(hdr + t)
    print(f"patched {os.path.basename(p)}: {t.count('- namespace: armada-jobs')} jobs")
