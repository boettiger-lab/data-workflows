"""#747: describe the re-geocoded geometry on the LIVE public-tpl/landvote collection.
Run after the build/ workflow has replaced the flat, hex and PMTiles. Counts measured
2026-11-29 on staging-747/landvote.parquet (MCP).

    python3 set_geocode_stac.py stac-collection.json
"""
import json
import sys

path = sys.argv[1]
c = json.load(open(path))
d = c["description"]
for old, new in (("the file has 3,866 rows", "the file has 3,619 rows"),
                 ("a raw SUM over all 3,866 rows gives ~$437 billion",
                  "a raw SUM over all 3,619 rows gives ~$411 billion")):
    assert old in d, old
    d = d.replace(old, new)
GEO = (
    "\n\n**Geometry.** Rebuilt in November 2026 so that every record lies in its own state; an earlier "
    "build matched places by name without the state, putting 603 measures in the wrong state "
    "(Claremont CA in New Hampshire). Boundaries are Census TIGER 2024, so a record shows its "
    "jurisdiction's 2024 boundary, not its boundary in the year of the vote. `geometry_source` says "
    "how each record was placed: `state` and `county` (those measures' own boundaries); `place` or "
    "`county_subdivision` (a municipality matched by name within its state and county, Census id in "
    "`census_geoid`); `kept` (a special-district member place already inside its own county); "
    "`county_fallback` (no reliable match, so the county named on the record: 396 special-district "
    "rows whose member place is not recorded, and 27 municipal rows, mostly park districts and places "
    "renamed since the vote). Treat `county_fallback` records as located to their county only.")
c["description"] = d + GEO

cols = {
    "geometry_source": ("string", "How the record's geometry was placed: state, county, place, "
                        "county_subdivision, kept or county_fallback (see the collection description).",
                        ["state", "county", "place", "county_subdivision", "kept", "county_fallback"]),
    "census_geoid": ("string", "Census TIGER 2024 GEOID of the matched place or county subdivision; "
                     "null for other records.", None),
}
top = c["table:columns"]
names = [x["name"] for x in top]
for k, (t, desc, vals) in cols.items():
    assert k not in names
    e = {"name": k, "type": t, "description": desc}
    if vals:
        e["values"] = vals
    top.insert(names.index("geom"), e)
    names = [x["name"] for x in top]
for key in ("landvote-parquet", "landvote-hex", "landvote-pmtiles"):
    a = c["assets"].get(key)
    if not a or "table:columns" not in a:
        continue
    an = [x["name"] for x in a["table:columns"]]
    for k, (t, _, _) in cols.items():
        if k not in an:
            pos = an.index("geom") if "geom" in an else (an.index("h8") if "h8" in an else len(an))
            a["table:columns"].insert(pos, {"name": k, "type": t})
            an = [x["name"] for x in a["table:columns"]]
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok")
