#!/usr/bin/env python3
"""Make a considered style a collection's default, in place (#1103).

    python3 set_default.py COLLECTION.json OLD_KEY NEW_KEY [NEW_ASSET.json]

OLD_KEY keeps its style but is no longer the default. NEW_KEY becomes the default; it is
added from NEW_ASSET.json when the collection lacks it. The thumbnail's description is
pointed at the new default. Everything else on the live collection is kept.
"""
import json
import sys

coll_path, old, new = sys.argv[1:4]
c = json.load(open(coll_path))
A = c["assets"]
assert "default" in A[old]["roles"], f"{old} is not the default"
if new not in A:
    A[new] = json.load(open(sys.argv[4]))
A[old]["roles"] = ["style"]
A[new]["roles"] = ["style", "default"]
A["thumbnail"]["description"] = f"Preview drawn from the collection's default style {new}."
json.dump(c, open(coll_path, "w"), indent=2, ensure_ascii=False)
print("ok", new)
