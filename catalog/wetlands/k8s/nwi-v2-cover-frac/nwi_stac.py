"""STAC update for the NWI hex with cover_frac (#1082), applied to the LIVE wetlands-nwi collection by
nwi-cover-frac-publish.yaml after the staged hex is copied over nwi-v2/hex/.

  nwi_stac.py <collection.json>

Measured on the staged hex, 2026-11-28 (duckdb-geo): 38,065,251 features, the same as the live hex
and the flat file; no NULL cover_frac; on 210,309 California features the cover_frac-weighted cell
area matches ACRES within 0.08%. NWI polygons do not overlap one another, so the fractions of the
features sharing a cell add (LEAST(SUM(cover_frac), 1) per cell); MAX would drop neighbours.
"""
import json
import sys

HEX = """Resolution columns: h10 (native), h9, h8, h0. h9, h8 and h0 are parent keys of each h10 cell, for joins and partitioning (h0 is the partition key), not units of area.

One row per (wetland feature, resolution-10 cell the feature overlaps), including cells it covers only in part, with `cover_frac`, the share of the cell's area inside the feature (1 for a cell wholly inside it). Weight each cell by `cover_frac` when measuring area: an unweighted count of cells counts every boundary cell whole, which overstates small and narrow wetlands. Per cell, take `LEAST(SUM(cover_frac), 1)`: NWI features do not overlap one another, so the fractions of features sharing a cell add.

```sql
-- correct for NWI: LEAST(SUM(cover_frac), 1) per cell
-- wrong for NWI: MAX(cover_frac) per cell, the rule for overlapping layers such as WDPA, drops neighbouring wetlands that share the cell
SELECT h10, LEAST(SUM(cover_frac), 1) AS f
FROM read_parquet('s3://public-wetlands/nwi-v2/hex/h0=*/data_0.parquet')
WHERE WETLAND_TYPE = 'Freshwater Emergent Wetland'
GROUP BY h10
```

`ACRES`, `Shape_Area` and `Shape_Length` are per-feature values repeated on every row of a feature, so read them once per `_cng_fid`. Coverage: 10 h0 partitions over the contiguous US, Alaska and Hawaii. Rebuilt 2026-11-28 from the same flat GeoParquet (conversion of 2026-05-12)."""

COVER = ("Share of the h10 cell's area inside the wetland feature, from just above 0 to 1 (1 when the "
         "cell is wholly inside). Combine the features in a cell with LEAST(SUM(cover_frac), 1): NWI "
         "polygons do not overlap, so their fractions add, and MAX(cover_frac) would leave out "
         "neighbouring wetlands. Polygon edges are taken as straight lines in longitude and latitude, "
         "as in H3.")

path = sys.argv[1]
c = json.load(open(path))
assert c["id"] == "wetlands-nwi", c["id"]
a = c["assets"]["nwi-hex"]
a["description"] = HEX
cols = a["table:columns"]
if not any(x["name"] == "cover_frac" for x in cols):
    i = next(i for i, x in enumerate(cols) if x["name"] == "h9")
    cols.insert(i, {"name": "cover_frac", "type": "float32"})
d = c["table:columns"]
if not any(x["name"] == "cover_frac" for x in d):
    i = next(i for i, x in enumerate(d) if x["name"] == "h9")
    d.insert(i, {"name": "cover_frac", "type": "float32", "description": COVER})
for x in d:
    if x["name"] == "cover_frac":
        x["description"] = COVER
for x in d:
    if x["name"] == "h10":
        x["description"] = "H3 cell ID at resolution 10 (native): a cell the wetland feature overlaps."
    if x["name"] in ("h9", "h8"):
        x["description"] = (f"H3 cell ID at resolution {x['name'][1:]}, the parent of the native cell. "
                            "A join and partition key, not a unit of area.")
a["created"] = "2026-11-28T00:00:00Z"
c["updated"] = "2026-11-28T00:00:00Z"
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("wetlands-nwi updated")
