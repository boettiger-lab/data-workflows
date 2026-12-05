#!/usr/bin/env python3
"""Land groups for WCB board actions, and their crosswalk to Almanac sites (#1121).

    python3 wcb_land.py OUTDIR

Reads the published WCB flat and hex and the Almanac sites hex over the internal S3
endpoint, and writes OUTDIR/land.parquet, OUTDIR/almanac-crosswalk.parquet and
OUTDIR/stats.json.

Rule (agreed on #1121): each WCB board action (ProjectID) is a set of res-10 cells (overlap polyfill).
Records are taken largest first; an unassigned record anchors a new group, and every
unassigned record sharing >= 90% of the anchor's cells joins it. A record merely
inside a larger one shares less than 90% of the larger record's cells and so keeps
its own group. A group's land_id is its anchor's ProjectID.

Crosswalk: a group (union of its records' cells) and an Almanac site cover mostly the
same land when their shared cells are >= 50% of each.
"""
import json
import os
import sys

import duckdb

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
WCB = "s3://public-tpl/wcb-approved-projects.parquet"
WCB_HEX = "s3://public-tpl/wcb-approved-projects/hex/h0=*/data_0.parquet"
ALM_HEX = "s3://public-tpl/conservation-almanac-2024-sites/hex/h0=*/data_0.parquet"
DISCLAIMER = "Polygons do not represent actual project area"
NEAR, MOSTLY = 0.9, 0.5

con = duckdb.connect()
con.execute("INSTALL httpfs; LOAD httpfs;")
con.execute("""CREATE SECRET nrp (TYPE s3, KEY_ID ?, SECRET ?, ENDPOINT 'rook-ceph-rgw-nautiluss3.rook',
               URL_STYLE 'path', USE_SSL false, REGION 'us-east-1')""",
            [os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"]])

con.execute(f"""CREATE TABLE rec AS SELECT _cng_fid, ProjectID,
    coalesce(Comment ILIKE '%{DISCLAIMER}%', false) AS polygon_not_project_area
    FROM read_parquet('{WCB}')""")
# The unit is the ProjectID: a few board actions are stored as two polygons (1999063) or a
# duplicated row (2023023), and one board action belongs to one land group.
con.execute(f"""CREATE TABLE c AS SELECT DISTINCT r.ProjectID fid, h.h0, h.h10
    FROM read_parquet('{WCB_HEX}') h JOIN rec r USING (_cng_fid)""")
con.execute("CREATE TABLE n AS SELECT fid, COUNT(*) cells FROM c GROUP BY fid")
pairs = con.execute(f"""
    SELECT x.fid a, y.fid b, COUNT(*) shared FROM c x JOIN c y
      ON x.h0 = y.h0 AND x.h10 = y.h10 AND x.fid < y.fid GROUP BY ALL""").fetchall()
cells = dict(con.execute("SELECT fid, cells FROM n").fetchall())
pid = {p: p for (p,) in con.execute("SELECT DISTINCT ProjectID FROM rec").fetchall()}
missing = sorted(set(pid) - set(cells))
assert not missing, f"board actions with no hex cells: {missing[:20]}"
n_hex = con.execute(f"SELECT COUNT(DISTINCT _cng_fid) FROM read_parquet('{WCB_HEX}')").fetchone()[0]
assert n_hex == con.execute("SELECT COUNT(*) FROM rec").fetchone()[0], "a record is missing from the hex"

shared = {}
for a, b, s in pairs:
    shared.setdefault(a, {})[b] = s
    shared.setdefault(b, {})[a] = s

order = sorted(cells, key=lambda f: (-cells[f], pid[f], f))   # largest first, ties by id
land, share = {}, {}
for f in order:
    if f in land:
        continue
    land[f], share[f] = f, 1.0
    for g, s in shared.get(f, {}).items():
        if g not in land and s >= NEAR * cells[f]:   # anchor is the larger (or equal) record
            land[g], share[g] = f, s / cells[f]

anchors = {a for a in land.values()}
ids = [pid[a] for a in anchors]
assert len(ids) == len(set(ids)), "two groups would share a land_id"
rows = [(f, land[f], pid[land[f]], f == land[f], round(share[f], 4)) for f in land]
con.execute("CREATE TABLE g (fid VARCHAR, anchor VARCHAR, land_id VARCHAR, is_anchor BOOLEAN, anchor_share DOUBLE)")
con.executemany("INSERT INTO g VALUES (?, ?, ?, ?, ?)", rows)

con.execute(f"""COPY (
    SELECT r._cng_fid, r.ProjectID, g.land_id, g.is_anchor, g.anchor_share,
           COUNT(*) OVER (PARTITION BY g.land_id) AS land_records, r.polygon_not_project_area
    FROM rec r JOIN g ON g.fid = r.ProjectID ORDER BY g.land_id, NOT g.is_anchor, r.ProjectID, r._cng_fid
) TO '{OUT}/land.parquet' (FORMAT parquet, COMPRESSION zstd)""")

con.execute("CREATE TABLE gc AS SELECT DISTINCT g.land_id, c.h0, c.h10 FROM c JOIN g ON g.fid = c.fid")
con.execute(f"""CREATE TABLE ac AS SELECT DISTINCT tpl_id, h0, h10 FROM read_parquet('{ALM_HEX}')
    WHERE h0 IN (SELECT DISTINCT h0 FROM gc)""")
con.execute(f"""COPY (
    WITH gn AS (SELECT land_id, COUNT(*) n FROM gc GROUP BY 1),
         an AS (SELECT tpl_id, COUNT(*) n FROM ac GROUP BY 1),
         s AS (SELECT gc.land_id, ac.tpl_id, COUNT(*) shared FROM gc JOIN ac USING (h0, h10) GROUP BY ALL)
    SELECT s.land_id, s.tpl_id, s.shared AS shared_cells,
           round(s.shared / gn.n, 4) AS share_of_land, round(s.shared / an.n, 4) AS share_of_site
    FROM s JOIN gn USING (land_id) JOIN an USING (tpl_id)
    WHERE s.shared >= {MOSTLY} * gn.n AND s.shared >= {MOSTLY} * an.n
    ORDER BY land_id, tpl_id
) TO '{OUT}/almanac-crosswalk.parquet' (FORMAT parquet, COMPRESSION zstd)""")

q = lambda sql: con.execute(sql).fetchone()
stats = {
    "records": q("SELECT COUNT(*) FROM rec")[0],
    "groups": len(anchors),
    "records_in_multi_record_groups": q(f"SELECT COUNT(*) FROM read_parquet('{OUT}/land.parquet') WHERE land_records > 1")[0],
    "largest_group": q(f"SELECT MAX(land_records) FROM read_parquet('{OUT}/land.parquet')")[0],
    "disclaimer_records": q("SELECT COUNT(*) FROM rec WHERE polygon_not_project_area")[0],
    "crosswalk_pairs": q(f"SELECT COUNT(*) FROM read_parquet('{OUT}/almanac-crosswalk.parquet')")[0],
    "crosswalk_groups": q(f"SELECT COUNT(DISTINCT land_id) FROM read_parquet('{OUT}/almanac-crosswalk.parquet')")[0],
    "crosswalk_sites": q(f"SELECT COUNT(DISTINCT tpl_id) FROM read_parquet('{OUT}/almanac-crosswalk.parquet')")[0],
}
json.dump(stats, open(f"{OUT}/stats.json", "w"), indent=2)
print(json.dumps(stats, indent=2))
