#!/usr/bin/env python3
"""Update the live conservation-almanac-2024-sites collection after the overlap re-hex (#1116).

    python3 set_stac.py COLLECTION.json OBJECTS.json

OBJECTS.json is `rclone lsjson -R` of the hex prefix, read by the job, so the hex asset's
`created` is the objects' own time. Everything else on the live collection is kept.
"""
import datetime
import json
import sys

path, objects = sys.argv[1:]
c = json.load(open(path))
created = max(o["ModTime"] for o in json.load(open(objects)))[:19] + "Z"

OLD = ("Hex aggregation retains 53,191 of 67,428 sites (~79%). Sites with very small or complex "
       "geometries that don't intersect any H3 resolution-10 cell are omitted from the hex variant "
       "— use the GeoParquet (sites) asset for complete coverage.")
NEW = "Every site is in the H3 hex asset, with the share of each cell it covers (`cover_frac`)."
if OLD in c["description"]:
    c["description"] = c["description"].replace(OLD, NEW)
assert "53,191" not in c["description"], "stale hex coverage sentence left in the description"

h = c["assets"]["conservation-almanac-2024-sites-hex"]
h["description"] = (
    "H3 cells at resolution 10, with parents 9, 8 and 0, partitioned by h0. h9, h8 and h0 are "
    "parent keys of each h10 cell, for joins and partitioning, not units of area.\n\n"
    "Every site has rows: one for each resolution-10 cell its polygon overlaps, including cells "
    "it covers only in part, so a site smaller than a cell still has one. Each row carries "
    "`cover_frac`, the share of that cell's area inside the site (1 for a cell wholly inside "
    "it): weight each cell's area by `cover_frac`, for a site's own area or for the area of "
    "sites inside another layer. Sites overlap one another (a fee purchase and a later easement "
    "on the same land), so for the area they cover together take `MAX(cover_frac)` per cell, "
    "rather than adding.\n\n"
    "Per-feature attribute columns (acres, comments, county, date, easement, owner, site, "
    "tpl_id and the other site attributes) are repeated on every hex cell the feature covers, "
    "so a raw SUM over hex rows double-counts; dedup by _cng_fid first, e.g. "
    "SELECT DISTINCT _cng_fid, acres."
)
h["created"] = created
names = [x["name"] for x in h["table:columns"]]
if "cover_frac" not in names:
    h["table:columns"].insert(names.index("h10") + 1, {"name": "cover_frac", "type": "float32"})

cols = c["table:columns"]
if not any(x["name"] == "cover_frac" for x in cols):
    i = next(i for i, x in enumerate(cols) if x["name"] == "h10")
    cols.insert(i + 1, {"name": "cover_frac", "type": "float32",
                        "description": "Share of the h10 cell's area that lies inside the site's "
                        "polygon, from just above 0 to 1 (1 when the cell is wholly inside). "
                        "Hex asset only."})

c["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok")
