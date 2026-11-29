"""#1077: one sentence on the (cell, ecoregion) row shape, near the top of the LIVE res-9 and
res-8 ecoregion hex descriptions. Asked by glen-benchmark and geo-query-2; it belongs in the
dataset STAC, not the shared guidance.

    python3 set_rowshape_note.py stac-collection.json
"""
import json
import sys

NOTE = ("One row per (cell, ecoregion): join only to weight by land_area_km2; to scope or "
        "mask, use SELECT DISTINCT h8, h0 or a SEMI JOIN.")
path = sys.argv[1]
c = json.load(open(path))
for k in ("ecoregion-hex-res9", "ecoregion-hex-res8"):
    a = c["assets"][k]
    d = a["description"]
    assert NOTE not in d, f"{k}: already applied"
    head, sep, rest = d.partition("\n\n")   # keep the 'Resolution columns' line first
    assert head.startswith("Resolution columns:") and sep, f"{k}: unexpected layout"
    a["description"] = head + "\n\n" + NOTE + "\n\n" + rest
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok")
