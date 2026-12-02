"""STAC update after the cross-state duplicates are removed from NWI (#1111), applied to the LIVE
wetlands/nwi collection.json by nwi-dedupe-publish.yaml.

  nwi_dedupe_stac.py <collection.json> <features> <dropped> <YYYY-MM-DD>

<features> and <dropped> are counted by the publish job from the files it publishes.
"""
import json
import re
import sys

path, n, drop, day = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
c = json.load(open(path))
assert c["id"] == "wetlands/nwi", c["id"]
a = c["assets"]

c["description"] = re.sub(r"\(~[\d.]+ million wetland features\)",
                          f"(~{n / 1e6:.0f} million wetland features)", c["description"])

DUP = (f"FWS's state downloads overlap at state borders, so a border wetland can appear in two to four "
       f"state files; {drop:,} such extra copies were removed on {day} (#1111), keeping the copy filed "
       f"under the state that contains the wetland's centroid.")
a["nwi-parquet"]["description"] = re.sub(
    r"Merged GeoParquet of all [\d,]+ NWI features across 50 states \+ DC\.",
    f"Merged GeoParquet of {n:,} NWI features across 50 states + DC, each wetland once. {DUP}",
    a["nwi-parquet"]["description"])
assert f"{n:,}" in a["nwi-parquet"]["description"]

h = a["nwi-hex"]["description"]
h = re.sub(r"Rebuilt 2026-11-28 from the same flat GeoParquet \(conversion of 2026-05-12\)\.",
           f"Built 2026-11-28 from the flat GeoParquet (conversion of 2026-05-12); the rows of the "
           f"{drop:,} cross-state duplicate features were removed on {day} (#1111), so features no "
           f"longer overlap at state borders.", h)
assert "#1111" in h
a["nwi-hex"]["description"] = h

p = a["nwi-pmtiles"]["description"]
if "#1111" not in p:
    a["nwi-pmtiles"]["description"] = p + (
        f" The tiles predate the removal of cross-state duplicates (#1111): a border wetland can be "
        f"drawn twice with the same shape, which does not change the map. Use the GeoParquet or hex "
        f"for counts and areas.")

for col in c["table:columns"]:
    if col["name"] == "state_code":
        col["description"] = ("Two-letter US state or territory abbreviation (50 states + 'DC') of the "
                              "state file the feature came from. A wetland that appears in several "
                              "state files is kept once, under the state that contains its centroid.")

stamp = f"{day}T00:00:00Z"
for k in ("nwi-parquet", "nwi-hex"):
    a[k]["updated"] = stamp
c["updated"] = stamp
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print(f"wetlands/nwi updated: {n:,} features, {drop:,} removed")
