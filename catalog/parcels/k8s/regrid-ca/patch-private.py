#!/usr/bin/env python3
# HAND-ROLLED: applies the edits cng-datasets cannot emit yet for a private office-store
# build on cirrus Armada (#1104). Run after every regeneration:
#   python3 patch-private.py <recipe-dir>
# Each edit is a tool gap (boettiger-lab/datasets#373); remove it when cng-datasets grows the option.
import glob, os, re, sys

import yaml

d = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
HDR = (
    "# DEVIATION from generated output (#1104), applied by patch-private.py:\n"
    "#   - AWS_HTTPS 'true': s3.carlboettiger.info is https-only; profiles have no https key\n"
    "#   - setup-bucket removed: it sets public-read + CORS, never on a private bucket\n"
    "#   - RCLONE_S3_NO_CHECK_BUCKET=true: rclone's pre-upload CreateBucket is denied to a scoped key\n"
    "#     (no bucket-create right by design), which failed every upload (datasets#373)\n"
)
# PMTiles (#1104 scope): z13-16, every parcel at every zoom, and only the tpl-internal /ca/
# tooltip fields (minus city/county) plus _cng_fid, which the merge counts. The generator cannot
# set any of this (datasets#383): max zoom is fixed at h3 res + 3, and parts always drop features.
TILE_FIELDS = ("_cng_fid,parcelnumb,address,owner,owntype,usedesc,zoning_description,gisacre,"
               "yearbuilt,landval,improvval,saledate,saleprice")
MIN_ZOOM, MAX_ZOOM = 13, 16
EXPECT_FEATURES = 12868224  # convert's --expect-features; the source's feature count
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

# armada-regrid-ca-pmtiles-overview.yaml: tiles start at z13, so there is no overview to build
# (datasets#383); armada-run.py skips the absent step and the merge no longer waits for it.
for f in ("workflow.yaml", "workflow-rbac.yaml", "armada-regrid-ca-setup-bucket.yaml",
          "armada-regrid-ca-pmtiles-overview.yaml",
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
    # The image is multi-arch since boettiger-lab/datasets#374, so pods may land on the arm64
    # nimbus nodes; drop the amd64 pin older patched files carry.
    t = t.replace("    nodeSelector:\n      kubernetes.io/arch: amd64\n", "")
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
    if p.endswith("-pmtiles-parts.yaml"):
        # The generated parts drop the densest features whenever a tile passes 500 KB or 200,000
        # features, at max zoom too: with ~185 attributes, dense z14 tiles lost parcels (#1104).
        hdr += (f"#   - parts: z{MIN_ZOOM}-{MAX_ZOOM}, no feature dropping, tooltip fields only (datasets#383, #1104)\n")
        t = t.replace("ogr2ogr -wrapdateline -datelineoffset 15 -f GeoJSONSeq /tmp/$PART.geojsonl",
                      f"ogr2ogr -wrapdateline -datelineoffset 15 -f GeoJSONSeq -select {TILE_FIELDS} /tmp/$PART.geojsonl")
        t = t.replace("        # -r1 and the drop flags match the single-pod job (#319). -Z: the parts build\n"
                      "        # only the high zooms; the overview pod builds the rest (#83).\n",
                      "        # Lossless: -r1 and no size or feature limit, so no tile drops a parcel; tiny\n"
                      "        # parcels are kept as drawn, not merged into dust (#1104).\n")
        t = re.sub(r"tippecanoe -o /tmp/\$PART\.pmtiles -l \$DATASET -r1 .*? /tmp/\$PART\.geojsonl",
                   f"tippecanoe -o /tmp/$PART.pmtiles -l $DATASET -r1 --no-feature-limit --no-tile-size-limit "
                   f"--no-tiny-polygon-reduction --force -Z {MIN_ZOOM} -z {MAX_ZOOM} /tmp/$PART.geojsonl", t)
        n = t.count("--no-tile-size-limit")
        assert n == t.count("- namespace: armada-jobs") and "-select _cng_fid" in t and "densest" not in t, \
            "parts command changed shape; update patch-private.py"
    if p.endswith("-pmtiles-merge.yaml"):
        hdr += ("#   - merge: no overview; fails unless every parcel is in the z13 and z16 tiles (#1104)\n")
        doc = yaml.safe_load(t)
        cmd = doc["jobs"][0]["podSpec"]["containers"][0]["command"]
        c = cmd[2]
        if "EXPECT=" not in c:
            for a, b in (
                ("# Every index must have left its tiles or an .empty marker, and the overview\n# must be there;",
                 "# Every index must have left its tiles or an .empty marker;"),
                ('if [ ! -f /tmp/parts/overview.pmtiles ]; then echo "✗ missing overview"; MISSING=$((MISSING + 1)); fi\n', ""),
                ("of 9 PMTiles inputs missing", "of 8 PMTiles parts missing"),
                ("/tmp/parts/overview.pmtiles $PARTS", "$PARTS"),
                ("cng-datasets pmtiles-check /tmp/$DATASET.pmtiles\n",
                 "cng-datasets pmtiles-check /tmp/$DATASET.pmtiles\n"
                 "# Every parcel must be in the tiles at the min and max zoom, or the map has holes\n"
                 "# (#1104). Count distinct _cng_fid; a parcel crossing tiles appears more than once.\n"
                 f"EXPECT={EXPECT_FEATURES}\n"
                 f"for Z in {MIN_ZOOM} {MAX_ZOOM}; do\n"
                 "  N=$(tippecanoe-decode -Z $Z -z $Z /tmp/$DATASET.pmtiles | grep -o '\"_cng_fid\": *[0-9]*' \\\n"
                 "    | sort -u -S 4G -T /tmp | wc -l)\n"
                 '  echo "z$Z: $N distinct parcels in the tiles, $EXPECT in the source"\n'
                 '  if [ "$N" -ne "$EXPECT" ]; then echo "✗ z$Z tiles differ from the source by $((EXPECT - N)) parcels; not publishing."; exit 1; fi\n'
                 "done\n"),
            ):
                assert a in c, f"merge command changed shape at {a[:40]!r}; update patch-private.py"
                c = c.replace(a, b)
            cmd[2] = c
        yaml.add_representer(str, lambda d, v: d.represent_scalar(
            "tag:yaml.org,2002:str", v, style="|" if "\n" in v else None))
        t = yaml.dump(doc, sort_keys=False, width=1000, allow_unicode=True)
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
