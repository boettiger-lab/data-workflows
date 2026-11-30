"""Adds the resolution-8 rollup asset (#1081) to the LIVE pad-us-4.1-combined collection.

  rollup_stac.py <collection.json>

Checked with duckdb-geo, 2026-11-28: the rollup's CONUS / '1-2' / 'Non-marine' total is
654,814.5 km2 (distinct-h10 union on the combined hex: 654,815) and California's is 92,763.3 km2
(92,763.30). 23 h0 partitions, 278,513,233 rows.
"""
import json
import sys

KEY = "combined-rollup-h8"
DESC = """Covered area at resolution 8, for state and national totals and shares: one row per (h8 cell, state, gap, category) with `covered_km2`, the area of the distinct resolution-10 cells under that h8 cell that any matching record covers. Overlapping Fee, Easement, Designation, Marine and Proclamation records count once, so the sum over h8 cells equals the distinct-cell area on `combined-hex` exactly, at about 1/49 of the rows.

Groups are precomputed, because covered areas do not add across groups (a cell under both a GAP 1 and a GAP 2 record would count twice). Pick one value of each column:
- `state`: a `State_Nm` code, or 'CONUS' (the 48 contiguous states and DC);
- `gap`: '1', '2', '3', '4', '1-2' (GAP 1 or 2) or '1-4' (any status);
- `category`: a `Category` value, 'All', or 'Non-marine' (every Category except 'Marine').

```sql
-- contiguous-US area protected at GAP 1 or 2, excluding Marine
SELECT SUM(covered_km2) FROM read_parquet('s3://public-padus/padus-4-1/combined/rollup-h8/h0=*/data_0.parquet')
WHERE state = 'CONUS' AND gap = '1-2' AND category = 'Non-marine'
```

For an overlay with another resolution-8 layer, join on h8 and h0 and weight by `covered_km2`. Use `combined-hex` for anything finer than resolution 8, any other filter combination, or record-level attributes."""

COLS = [
    ("state", "string", "State of the covered cells: a PAD-US `State_Nm` code, or 'CONUS' for the 48 contiguous states and DC (every code except AK, HI, PR, GU, VI, AS, MP, UM and UNKF)."),
    ("gap", "string", "GAP status group. Values: 1=GAP 1, 2=GAP 2, 3=GAP 3, 4=GAP 4, 1-2=GAP 1 or 2, 1-4=any status."),
    ("category", "string", "Category group: a PAD-US `Category` value, 'All', or 'Non-marine' (every Category except 'Marine')."),
    ("covered_km2", "float64", "Area in square kilometres of the distinct resolution-10 cells under this h8 cell that the row's records cover; overlapping records count once. Adds across h8 cells for one choice of state, gap and the record-type column."),
    ("n_h10", "int32", "Number of distinct covered resolution-10 cells behind `covered_km2`."),
]

path = sys.argv[1]
c = json.load(open(path))
assert c["id"] == "pad-us-4.1-combined", c["id"]
d = c["table:columns"]
by = {x["name"]: x for x in d}
# state and category reuse the live State_Nm / Category code lists, plus the rollup's own groups
st_vals = by["State_Nm"]["values"]
st_def = by["State_Nm"]["description"].split("Values:", 1)[1].strip()
cat_vals = by["Category"]["values"]
cat_def = by["Category"]["description"].split("Values:", 1)[1].split(" For marine areas")[0].strip()
extra = {
    "state": (["CONUS"] + st_vals, "Values: CONUS=the 48 contiguous states and DC (every code except AK, HI, PR, GU, VI, AS, MP, UM and UNKF), " + st_def),
    "category": (cat_vals + ["All", "Non-marine"], "Values: " + cat_def.rstrip(".") + ", All=every Category, Non-marine=every Category except Marine"),
    "gap": (["1", "2", "3", "4", "1-2", "1-4"], None),
}
for n, t, desc in COLS:
    if n in by:
        continue
    col = {"name": n, "type": t, "description": desc}
    if n in extra:
        vals, vdesc = extra[n]
        col["values"] = vals
        if vdesc:
            col["description"] = desc.split(":")[0] + ". " + vdesc
    d.append(col)
c["assets"][KEY] = {
    "href": "https://s3-west.nrp-nautilus.io/public-padus/padus-4-1/combined/rollup-h8/h0=*/data_0.parquet",
    "type": "application/x-parquet",
    "title": "PAD-US 4.1 Combined covered area at resolution 8",
    "description": DESC,
    "roles": ["data"],
    "h3:native_resolution": 8,
    "h3:parent_resolutions": [0],
    "created": "2026-11-28T00:00:00Z",
    "table:columns": [{"name": "h8", "type": "uint64"}] + [{"name": n, "type": t} for n, t, _ in COLS]
                     + [{"name": "h0", "type": "int64"}],
}
c["updated"] = "2026-11-28T00:00:00Z"
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("pad-us-4.1-combined: rollup asset added")
