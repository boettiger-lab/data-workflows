#!/usr/bin/env python3
"""Record why the HydroBASINS default styles are one colour (#1103), in place.

    python3 set_styles.py COLLECTION.json STYLES_DIR

The four default styles draw basin outlines only, so the layer can sit over other data,
which is how the GLEN apps use it (in their "Boundaries" and "Divisions" groups, with no
paint of their own). The paint is kept as it is; this adds `glen:single_colour_reason` to
each style and the same text to its asset description. Everything else is kept.
"""
import json
import os
import sys

REASON = ("Basin boundaries drawn as outlines, so they can sit over other layers. The "
          "attributes are basin identifiers, links to the next basin downstream, and areas, "
          "which serve queries and joins rather than a map colouring.")
KEYS = {"style-level-03": "level-03.json", "style-level-04": "level-04.json",
        "style-level-05": "level-05.json", "style-unified": "unified.json"}

coll_path, styles = sys.argv[1:]
c = json.load(open(coll_path))
for key, fname in KEYS.items():
    a = c["assets"][key]
    assert a["href"].endswith("/styles/" + fname), (key, a["href"])
    assert "default" in a["roles"], key
    a["description"] = REASON
    p = os.path.join(styles, fname)
    s = json.load(open(p))
    paint = [l["paint"] for l in s["layers"]]
    assert all(x.get("fill-opacity", 1) == 0 for l, x in zip(s["layers"], paint)
               if l["type"] == "fill"), f"{fname}: expected an outline-only style"
    s["metadata"]["description"] = REASON
    s["metadata"]["glen:single_colour_reason"] = REASON
    json.dump(s, open(p, "w"), indent=2, ensure_ascii=False)
json.dump(c, open(coll_path, "w"), indent=2, ensure_ascii=False)
print("ok")
