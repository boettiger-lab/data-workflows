"""STAC update after the NWI PMTiles are rebuilt from the deduplicated GeoParquet (#1111), applied to
the LIVE wetlands/nwi collection.json by nwi-pmtiles-swap.yaml.

  nwi_pmtiles_stac.py <collection.json> <YYYY-MM-DD> <ISO time of the new tiles>
"""
import json
import sys

path, day, created = sys.argv[1], sys.argv[2], sys.argv[3]
c = json.load(open(path))
assert c["id"] == "wetlands/nwi", c["id"]
a = c["assets"]["nwi-pmtiles"]
OLD = ("The tiles predate the removal of cross-state duplicates (#1111): a border wetland can be drawn "
       "twice with the same shape, which does not change the map. Use the GeoParquet or hex for counts and areas.")
NEW = (f"Rebuilt {day} from the deduplicated GeoParquet (#1111), so each wetland is drawn once. "
       "Use the GeoParquet or hex for counts and areas.")
if NEW not in a["description"]:
    assert OLD in a["description"], "expected the pre-rebuild note"
    a["description"] = a["description"].replace(OLD, NEW)
a["created"] = created
c["updated"] = created
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("wetlands/nwi pmtiles asset updated")
