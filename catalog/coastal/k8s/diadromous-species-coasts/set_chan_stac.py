"""#1083: rewrite the LIVE diadromous-species-coasts collection.json for the layer rebuilt from
J. C. F. Chan's corrected list (rebuild_list.py). Counts measured 2026-11-30 on the rebuilt
tables and list; the input checksum is recomputed by rebuild-chan.yaml (MANIFEST-chan.tsv).

    python3 set_chan_stac.py collection.json UPDATED_ISO
"""
import json
import sys

path, updated = sys.argv[1], sys.argv[2]
c = json.load(open(path))
REC = "https://github.com/boettiger-lab/data-workflows/tree/main/catalog/coastal/k8s/diadromous-species-coasts"
SHA = "f663819a3095ecb3466525d9dd5cd017aaffd839c64eb1d5aa04e905bf406a24"


def sub(text, old, new):
    assert old in text, old[:70]
    return text.replace(old, new, 1)


d = c["description"]
d = sub(d, "this collection maps the 556 species on a list compiled by J. C. F. Chan",
        "this collection maps the 558 species on a list compiled by J. C. F. Chan")
d = sub(d, "amphidromous snails from Chan et al., in press) that have an IUCN range",
        "amphidromous snails from Chan et al., in press; corrected by him in November 2026) that have an IUCN range")
a = d.index("The annotated species list (species.csv)")
b = d.index("Terms:")
d = d[:a] + (
    "The annotated species list (species.csv) gives each of the 763 names (442 fishes, 221 shrimps, 100 snails), "
    "how it was matched to the GBIF Backbone and IUCN 2025, links to both, and the compiler's comments on the "
    "matches: 572 names have an IUCN range that counts, which come to 558 IUCN species (366 fishes, 162 shrimps, "
    "30 snails). Several snail names are synonyms of one another, so 100 snail names make 30 species with ranges. "
    "The compiler's corrections are applied: names he updated are matched under the current name first (for example "
    "Ctenogobius fasciatus), names he confirmed as valid are matched only under their own name, two unidentified "
    "genus-only entries are left out, and the family of 12 Septaria and Smaragdia entries is corrected to Neritidae.\n\n"
    "Ranges coded only as possibly extant are not counted (8 names), nor extinct ones (4).\n\n") + d[b:]
a = d.index("Source:")
d = d[:a] + (
    "Source: J. C. F. Chan's corrected, annotated species list, received 30 November 2026 "
    f"(511,261 bytes, SHA-256 {SHA}); IUCN 2025 range maps from the catalog's iucn-ranges-2025. Names were matched "
    "to the GBIF Backbone (strict, with the list's taxon as a hint) on 30 November 2026, and the tables built by "
    f"rebuild_list.py ({REC}).")
c["description"] = d

c["sci:citation"] = ("IUCN 2025. The IUCN Red List of Threatened Species. Version 2025-2. https://www.iucnredlist.org. "
                     "Species list compiled and corrected by J. C. F. Chan (November 2026). Accessed 2026-11-30.")
for l in c["links"]:
    if l.get("rel") == "via":
        l.update(href=REC, title="Recipe that built the tables from the corrected list")
A = c["assets"]
A["diadromous-iucn-species-hex"]["description"] = (
    "One row per species and resolution 5 cell its IUCN range covers: 5,248,169 rows, 558 species, 787,576 cells. "
    "A species appears on every cell of its range, so count species with COUNT(DISTINCT id_no). Native resolution 5, "
    "the IUCN range resolution, so there is no h8 column.")
A["diadromous-iucn-richness-hex"]["description"] = (
    "One row per resolution 5 cell with at least one species: 787,576 cells, up to 83 species in a cell. Counts of "
    "species are per cell; adding them across cells counts a species once for every cell it covers, so for the "
    "number of species in an area use the species table. Native resolution 5, so there is no h8 column.")
A["diadromous-species-csv"]["title"] = "Annotated diadromous species list (763 names)"
A["diadromous-species-csv"]["description"] = (
    "The species list as corrected by its compiler, one row per name, with how each name was matched to the GBIF "
    "Backbone and IUCN 2025, links to both, and the compiler's comments (JC comments).")
for k in A:
    A[k]["created"] = updated

cols = {x["name"]: x for x in c["table:columns"]}
cols["name_status"]["description"] = ("How the name matched. Values: accepted=accepted name (or confirmed as valid by "
    "the list's compiler), synonym=GBIF synonym, misspelling=spelling corrected or name updated, "
    "misspelling and synonym=both, not found=no GBIF match.")
cols["name_status"]["values"] = ["accepted", "misspelling", "misspelling and synonym", "not found", "synonym"]
cols["iucn_range"]["values"] = ["no", "no: extinct", "no: origin uncertain", "no: possibly extant only", "no: presence uncertain", "yes"]
cols["Notes"]["description"] = "The compiler's notes, and any correction made here (the family of 12 snail entries)."
assert "JC comments" not in cols
c["table:columns"].append({"name": "JC comments", "type": "string",
                           "description": "The list compiler's comments on the matches (November 2026): 'Correct', or the name he considers valid and its authority."})
A["diadromous-species-csv"]["table:columns"].append({"name": "JC comments", "type": "string"})
c["updated"] = updated
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok")
