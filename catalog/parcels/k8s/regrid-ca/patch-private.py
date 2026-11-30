#!/usr/bin/env python3
# HAND-ROLLED: applies the edits cng-datasets cannot emit yet for a private office-store
# build on cirrus Armada (#1104). Run after every regeneration:
#   python3 patch-private.py <recipe-dir>
# Each edit is a tool gap (boettiger-lab/datasets#373); remove it when cng-datasets grows the option.
import glob, os, sys

d = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
HDR = (
    "# DEVIATION from generated output (#1104), applied by patch-private.py:\n"
    "#   - AWS_HTTPS 'true': s3.carlboettiger.info is https-only; profiles have no https key\n"
    "#   - nodeSelector kubernetes.io/arch=amd64: image not verified on the arm64 GB10s\n"
    "#   - setup-bucket removed: it sets public-read + CORS, never on a private bucket\n"
)
CONVERT_EPH = "80Gi"  # 18.9 GiB FileGDB localized with rclone, plus scratch

for f in ("workflow.yaml", "workflow-rbac.yaml", "armada-regrid-ca-setup-bucket.yaml",
          *glob.glob(os.path.join(d, "regrid-ca-*.yaml"))):
    p = f if os.path.isabs(f) else os.path.join(d, f)
    if os.path.exists(p):
        os.remove(p)

for p in sorted(glob.glob(os.path.join(d, "armada-*.yaml"))):
    t = open(p).read()
    if t.startswith("# DEVIATION"):
        continue
    t = t.replace("- name: AWS_HTTPS\n        value: 'false'", "- name: AWS_HTTPS\n        value: 'true'")
    t = t.replace("  podSpec:\n    restartPolicy: Never\n",
                  "  podSpec:\n    restartPolicy: Never\n    nodeSelector:\n      kubernetes.io/arch: amd64\n")
    hdr = HDR
    if p.endswith("-convert.yaml"):
        hdr += f"#   - convert ephemeral-storage {CONVERT_EPH}: the source is localized before converting\n"
        for blk in ("requests", "limits"):
            t = t.replace(f"        {blk}:\n          cpu: '4'\n          memory: 32Gi\n",
                          f"        {blk}:\n          cpu: '4'\n          memory: 32Gi\n          ephemeral-storage: {CONVERT_EPH}\n")
    assert "value: 'false'" not in t, p
    open(p, "w").write(hdr + t)
    print(f"patched {os.path.basename(p)}: {t.count('- namespace: armada-jobs')} jobs")
