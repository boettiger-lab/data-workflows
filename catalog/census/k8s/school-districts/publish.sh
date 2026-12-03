#!/usr/bin/env bash
# Publish census-2026 school district collections (#1114). Runs in the publish job; args are layers.
# For each layer: default style and thumbnail (cng-datasets), source checksums beside the data,
# README and AGENTS.md, the collection through the publish guard, and a child link in
# public-census/catalog.json, each through stac-publish-guard (mounted as /in/guard.py).
set -euo pipefail
B=public-census
declare -A COL=([unsd]="" [elsd]=HIGRADE [scsd]=LOGRADE)
declare -A LABEL=([elsd]="highest grade" [scsd]="lowest grade")
declare -A TITLE=([unsd]="Unified School Districts 2026" [elsd]="Elementary School Districts 2026" [scsd]="Secondary School Districts 2026")
for l in "$@"; do
  p=census-2026/$l
  cp -L /in/$l.json /tmp/c.json
  why=$(python3 -c "import json,sys;a=json.load(open('/tmp/c.json'))['assets'];print([v['description'] for k,v in a.items() if k.startswith('style-')][0])")
  stem=$(python3 -c "import json;a=json.load(open('/tmp/c.json'))['assets'];print([v['href'] for k,v in a.items() if k.startswith('style-')][0].rsplit('/',1)[1][:-5])")
  style=s3://$B/$p/styles/$stem.json
  if [ -n "${COL[$l]}" ]; then
    cng-datasets style s3://$B/$p.pmtiles --output "$style" --parquet s3://$B/$p.parquet \
      --column "${COL[$l]}" --kind categorical --collection /tmp/c.json --asset $l-pmtiles \
      --title "${TITLE[$l]}" --label "${LABEL[$l]}" --why "$why" --layer $l
  else
    cng-datasets style s3://$B/$p.pmtiles --output "$style" --single-colour "$why" \
      --color "#2b6cb0" --title "${TITLE[$l]}" --layer $l
  fi
  cng-datasets vector-thumbnail --style "$style" --parquet s3://$B/$p.parquet --output s3://$B/$p/thumbnail.png
  rclone copyto nrp:$B/raw/census-2026/school-districts/$l/SHA256SUMS nrp:$B/$p/source-SHA256SUMS.txt --retries 6
  rclone copyto -L /in/$l.README.md nrp:$B/$p/README.md --retries 6
  rclone copyto -L /in/AGENTS.md nrp:$B/$p/AGENTS.md --retries 6
  rclone cat nrp:$B/$p/collection.json > /tmp/live.json 2>/dev/null || : > /tmp/live.json
  python3 /in/guard.py /tmp/c.json /tmp/live.json
  rclone copyto /tmp/c.json nrp:$B/$p/collection.json --retries 6
  rclone cat nrp:$B/catalog.json > /tmp/plive.json
  cp /tmp/plive.json /tmp/p.json
  python3 /in/add_child.py /tmp/p.json ./$p/collection.json "US Census 2026 ${TITLE[$l]% 2026}"
  python3 /in/guard.py /tmp/p.json /tmp/plive.json
  rclone copyto /tmp/p.json nrp:$B/catalog.json --retries 6
  echo "published $p"
done
