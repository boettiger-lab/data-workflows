"""Answer-first notes from glen-benchmark's qwen3.6 study (f1129), on six LIVE collections.

    python3 set_notes.py <bucket/path> stac-collection.json

Each note goes near the top of an asset description (after its 'Resolution columns' line), and
every edit asserts it has not been applied yet, so a re-run fails instead of doubling a note.
Facts checked 2026-11-29 on public-wdpa/wdpa.parquet: 33,632 parcels with STATUS_YR = 0, 44 with
a semicolon-separated ISO3 (e.g. BLR;POL), REALM in Terrestrial/Coastal/Marine.
"""
import json
import sys

WDPA = ("STATUS_YR 0 means the year is unknown, so filter STATUS_YR > 0 before comparing years. ISO3 "
        "can list several countries separated by semicolons (BLR;POL), so match a country with "
        "list_contains(string_split(ISO3, ';'), 'CAN'). Select sea area with an ocean mask, not REALM.")


def only_native(res, use):
    return (f"Only for a feature whose native resolution is {res}. For region-wide shares, or with a layer "
            f"whose native resolution is 10, use the resolution-10 asset ({use}).")


COARSE = ("To overlay a finer layer (native resolution 9 or 10) on these resolution 8 cells, average the "
          "finer layer's fraction over each cell's children, weighting each child by its area. Taking the "
          "maximum over the children, or matching on h8 with DISTINCT, counts the whole cell as covered "
          "when any one child is.")

EDITS = {
    "public-wdpa/wdpa": [("wdpa-hex", WDPA, "after:For a share of land")],
    "public-ca30x30/conserved-areas-terrestrial-2025": [
        ("conserved-areas-terrestrial-2025-hex-weights-res9", only_native(9, "conserved-areas-terrestrial-2025-hex-weights"), "top"),
        ("conserved-areas-terrestrial-2025-hex-weights-res8", only_native(8, "conserved-areas-terrestrial-2025-hex-weights"), "top")],
    "public-ca30x30/ecoregion": [
        ("ecoregion-hex-res9", only_native(9, "ecoregion-hex"), "top"),
        ("ecoregion-hex-res8", only_native(8, "ecoregion-hex"), "top")],
    "public-wetlands/glwd": [("glwd-class-area-hex", COARSE, "top")],
    "public-cdfw/ace/terrestrial-biodiversity-summary": [("terrestrial-biodiversity-summary-hex", COARSE, "top")],
    "public-hydrobasins": [("level-03-hex", COARSE, "top")],
}


def place(desc, note, where):
    assert note not in desc, "already applied"
    if where == "top":
        head, sep, rest = desc.partition("\n\n")
        if head.startswith("Resolution columns") and sep:
            return head + "\n\n" + note + "\n\n" + rest
        return note + "\n\n" + desc
    anchor = where.split(":", 1)[1]
    i = desc.index(anchor)
    j = desc.find("\n\n", i)
    j = len(desc) if j < 0 else j
    return desc[:j] + "\n\n" + note + desc[j:]


key, path = sys.argv[1], sys.argv[2]
c = json.load(open(path))
for asset, note, where in EDITS[key]:
    a = c["assets"][asset]
    a["description"] = place(a["description"], note, where)
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok", key, len(EDITS[key]))
