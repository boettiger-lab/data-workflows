"""Write stac-collection.json and README.md for public-coastal/diadromous-species-coasts (#1083).

usage: gen_stac.py <outdir> [MANIFEST.tsv]

Run in publish-stac.yaml after build.yaml has written the live files (PUBLISH=1), so each
asset's `created` is the object's Last-Modified. Counts and value ranges were measured on the
staged tables 2026-11-29 (MCP); sizes and SHA-256s of the inputs come from build.yaml's
MANIFEST.tsv (raw/diadromous-species-coasts/), which the job passes in.
"""
import json
import os
import re
import sys
import urllib.request

OUT = sys.argv[1]
MANIFEST = sys.argv[2] if len(sys.argv) > 2 else None
B = "https://s3-west.nrp-nautilus.io/public-coastal"
P = "diadromous-species-coasts"
D = f"{B}/{P}"
SP = f"{D}/iucn/species/hex/h0=*/data_0.parquet"
RI = f"{D}/iucn/richness/hex/h0=*/data_0.parquet"
CSV = f"{D}/species.csv"
SRC = "https://github.com/SchmidtDSE/coasts/tree/43604e5/analysis/diadromous-species"


LIST = P + ("/staging" if os.environ.get("FROM_STAGING") else "")   # FROM_STAGING=1: dry run before publishing


def last_modified(prefix):
    x = urllib.request.urlopen(f"{B}/?list-type=2&prefix={LIST}/{prefix}").read().decode()
    stamps = re.findall(r"<LastModified>([^<]+)<", x)
    return max(stamps)[:19] + "Z" if stamps else None


C_SP, C_RI, C_CSV = last_modified("iucn/species/hex/"), last_modified("iucn/richness/hex/"), last_modified("species.csv")
CREATED = max(t for t in (C_SP, C_RI, C_CSV) if t)

inputs = ""
if MANIFEST:
    rows = [l.rstrip("\n").split("\t") for l in open(MANIFEST)][1:]
    inputs = "; ".join(f"{r[0]} ({int(r[1]):,} bytes, SHA-256 {r[2]})" for r in rows)
    accessed = min(r[4] for r in rows)[:10]
else:
    accessed = CREATED[:10]

H3 = {
    "h5": "H3 cell id at resolution 5 (about 253 km² per cell), the resolution of the IUCN 2025 range maps.",
    "h0": "H3 cell id at resolution 0, the parent of h5, used as the partition key for hive-partitioned reads.",
}
TAXON = {"Fish": "fishes (Delgado & Ruzzante 2020)", "Shrimp": "amphidromous shrimps (de Mazancourt & Ravaux 2024)",
         "Snail": "amphidromous snails (Chan et al., in press)"}
LIFE = {"amphidromous": "moves between fresh water and the sea, but not to breed",
        "anadromous": "spawns in fresh water and grows at sea",
        "catadromous": "spawns at sea and grows in fresh water"}

COLS = [
    {"name": "id_no", "type": "int64", "description": "IUCN species id; joins to the IUCN 2025 range maps (iucn-ranges-2025) and the IUCN taxonomy."},
    {"name": "sci_name", "type": "string", "description": "Scientific name as in the IUCN 2025 range maps."},
    {"name": "taxon", "type": "string", "description": "Group on the species list. Values: " + ", ".join(f"{k}={v}" for k, v in TAXON.items()),
     "values": sorted(TAXON)},
    {"name": "life_history", "type": "string",
     "description": "Diadromous life history from the species list, normalised (semi- forms folded into the main class). Values: "
                    + ", ".join(f"{k}={v}" for k, v in LIFE.items()), "values": sorted(LIFE)},
    {"name": "species", "type": "int64", "description": "Number of species on the list whose IUCN range covers the cell (1 to 83)."},
    {"name": "fish", "type": "int64", "description": "Of those, fishes."},
    {"name": "shrimp", "type": "int64", "description": "Of those, shrimps."},
    {"name": "snail", "type": "int64", "description": "Of those, snails."},
    {"name": "amphidromous", "type": "int64", "description": "Of those, amphidromous species."},
    {"name": "anadromous", "type": "int64", "description": "Of those, anadromous species."},
    {"name": "catadromous", "type": "int64", "description": "Of those, catadromous species."},
    {"name": "h5", "type": "uint64", "description": H3["h5"]},
    {"name": "h0", "type": "int64", "description": H3["h0"]},
    # species.csv, published as compiled (column names as in the file)
    {"name": "Family", "type": "string", "description": "Family, as written on the species list."},
    {"name": "Species", "type": "string", "description": "Species name as written on the species list (before matching)."},
    {"name": "Life history", "type": "string", "description": "Life history as written on the species list (mixed case, with semi- forms such as semi-anadromous); the hex tables use the normalised life_history."},
    {"name": "Taxa", "type": "string", "description": "Fish, Shrimp or Snail.", "values": ["Fish", "Shrimp", "Snail"]},
    {"name": "Reference", "type": "string", "description": "Source of the name: Delgado & Ruzzante (2020), de Mazancourt & Ravaux (2024) or Chan et al. (in press)."},
    {"name": "Full ref.", "type": "string", "description": "Full citation of the source."},
    {"name": "Notes", "type": "string", "description": "The compiler's notes."},
    {"name": "matched_name", "type": "string", "description": "Name the list entry was matched to in the GBIF Backbone (spelling corrected where needed)."},
    {"name": "name_status", "type": "string",
     "description": "How the name matched. Values: accepted=accepted name, synonym=GBIF synonym, misspelling=spelling corrected by hand, misspelling and synonym=both, homonym only=GBIF knows the name only as a homonym in another group (left unmatched), genus only=no species given, not found=no GBIF match, doubtful=GBIF marks the name doubtful.",
     "values": ["accepted", "doubtful", "genus only", "homonym only", "misspelling", "misspelling and synonym", "not found", "synonym"]},
    {"name": "iucn_range", "type": "string",
     "description": "Whether the species has an IUCN 2025 range used here. Values: yes, no, no: possibly extant only, no: extinct, no: origin uncertain, no: presence uncertain.",
     "values": ["no", "no: extinct", "no: origin uncertain", "no: possibly extant only", "no: presence uncertain", "yes"]},
    {"name": "iucn_name", "type": "string", "description": "Name of the matched IUCN 2025 range."},
    {"name": "iucn_id", "type": "int64", "description": "IUCN species id of the match (the id_no of the hex tables); empty where unmatched."},
    {"name": "match_evidence", "type": "string", "description": "How the match was made, in words."},
    {"name": "gbif_record", "type": "string", "description": "GBIF species page of the matched name."},
    {"name": "gbif_accepted_record", "type": "string", "description": "GBIF species page of the accepted name, where the match is a synonym."},
    {"name": "iucn_assessment", "type": "string", "description": "IUCN Red List assessment page, where one is linked."},
]

COUNT_SQL = f"""-- diadromous species whose IUCN range covers a set of resolution 5 cells
SELECT COUNT(DISTINCT id_no) AS species
FROM read_parquet('{SP}')
WHERE h5 IN (/* the area's resolution 5 cells */)"""

DESC = f"""Where the world's diadromous fishes, shrimps and snails live, from IUCN 2025 range maps. Diadromous species move between fresh water and the sea during their lives; this collection maps the 556 species on a list compiled by J. C. F. Chan (fishes from Delgado & Ruzzante 2020, amphidromous shrimps from de Mazancourt & Ravaux 2024, amphidromous snails from Chan et al., in press) that have an IUCN range, on the H3 grid at resolution 5.

Two tables: one row per species and cell (which species occur where), and one row per cell with the number of species, split by group and life history (species richness). Count the species in an area from the first table, so that a species is counted once however many of the area's cells it covers:

```sql
{COUNT_SQL}
```

Ranges count where a species is extant or probably extant, and native or reintroduced. IUCN draws freshwater ranges by river basin and includes marine ranges, so a species' cells cover the whole basins it lives in and its time at sea. The grid is resolution 5 because that is the resolution of the IUCN 2025 range maps, so these tables carry h5 and h0 but no h8; join a finer layer with h3_cell_to_parent(its cell, 5).

The annotated species list (species.csv) gives each of the 898 names, how it was matched to the GBIF Backbone and IUCN 2025, and links to both: 644 names have an IUCN range, which come to 570 IUCN species, of which 556 have extant, native range cells.

Terms: the range tables derive from the IUCN Red List and fall under its Terms of Use, which restrict commercial use and ask that the Red List be cited. The species list was compiled by J. C. F. Chan from the publications cited in it; no separate licence for it has been stated.

Source: species-h5.parquet and richness-h5.parquet written 2026-11-28 by SchmidtDSE/coasts analysis/diadromous-species at commit 43604e5 ({SRC}), from the catalog's iucn-ranges-2025; species.csv is data/Diadromous_species_JCF_Chan.csv at the same commit. Inputs as staged, accessed {accessed}: {inputs or 'see raw/diadromous-species-coasts/MANIFEST.tsv'}."""

TITLE = "Diadromous fishes, shrimps and snails: IUCN 2025 ranges on H3 (coasts)"
col = {
    "stac_version": "1.1.0",
    "stac_extensions": ["https://stac-extensions.github.io/table/v1.2.0/schema.json",
                        "https://stac-extensions.github.io/scientific/v1.0.0/schema.json",
                        "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json",
                        "https://schemas.portolan-sdi.org/incubating/partition/v1.0.0/schema.json",
                        "https://stac-extensions.github.io/storage/v2.0.0/schema.json"],
    "type": "Collection", "id": "diadromous-species-coasts", "title": TITLE,
    "description": DESC, "license": "other",
    "keywords": ["diadromous", "amphidromous", "anadromous", "catadromous", "fishes", "shrimps", "snails",
                 "species richness", "IUCN", "H3", "coasts"],
    "sci:citation": f"IUCN 2025. The IUCN Red List of Threatened Species. Version 2025-2. https://www.iucnredlist.org. Species list compiled by J. C. F. Chan. Processed by the coasts project (SchmidtDSE/coasts, commit 43604e5). Accessed {accessed}.",
    "providers": [{"name": "International Union for Conservation of Nature (IUCN)", "roles": ["producer", "licensor"],
                   "url": "https://www.iucnredlist.org"},
                  {"name": "Coasts project (Schmidt Center for Data Science and Environment)", "roles": ["processor"],
                   "url": "https://github.com/SchmidtDSE/coasts"},
                  {"name": "Boettiger Lab", "roles": ["processor", "host"], "url": "https://github.com/boettiger-lab"}],
    "extent": {"spatial": {"bbox": [[-180.0, -90.0, 180.0, 90.0]]},
               "temporal": {"interval": [["2025-01-01T00:00:00Z", "2025-12-31T23:59:59Z"]]}},
    "created": CREATED, "updated": CREATED,
    "partition:scheme": "hive", "partition:strategy": "h3",
    "partition:keys": [{"name": "h0", "type": "int64", "description": "H3 resolution-0 cell id"}],
    "partition:glob": f"s3://public-coastal/{P}/iucn/species/hex/h0=*/data_0.parquet",
    "partition:file_count": 98,
    "storage:schemes": {"nrp": {"type": "custom-s3", "platform": "https://s3-west.nrp-nautilus.io", "bucket": "public-coastal"}},
    "table:columns": COLS,
    "links": [
        {"rel": "self", "href": f"{D}/stac-collection.json", "type": "application/json"},
        {"rel": "root", "href": "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json", "type": "application/json"},
        {"rel": "parent", "href": f"{B}/stac-collection.json", "type": "application/json"},
        {"rel": "license", "href": "https://www.iucnredlist.org/terms/terms-of-use", "type": "text/html", "title": "IUCN Red List Terms of Use"},
        {"rel": "about", "href": "https://www.iucnredlist.org", "type": "text/html", "title": "IUCN Red List"},
        {"rel": "via", "href": SRC, "type": "text/html", "title": "Coasts analysis that built the tables (commit 43604e5)"},
        {"rel": "derived_from", "href": "https://s3-west.nrp-nautilus.io/public-iucn/iucn-ranges-2025/stac-collection.json",
         "type": "application/json", "title": "IUCN 2025 species range maps"},
        {"rel": "describedby", "href": "./README.md", "type": "text/markdown", "title": "README"},
        {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown", "title": "Notes for agents"},
    ],
    "assets": {
        "diadromous-iucn-species-hex": {
            "href": SP, "type": "application/x-parquet", "roles": ["data"], "created": C_SP,
            "title": "Diadromous species by H3 cell (IUCN ranges, resolution 5)",
            "description": "One row per species and resolution 5 cell its IUCN range covers: 5,273,097 rows, 556 species, 787,578 cells. A species appears on every cell of its range, so count species with COUNT(DISTINCT id_no). Native resolution 5, the IUCN range resolution, so there is no h8 column.",
            "h3:native_resolution": 5, "h3:parent_resolutions": [0],
            "table:columns": [{"name": n, "type": t} for n, t in
                              (("h5", "uint64"), ("id_no", "int64"), ("sci_name", "string"), ("taxon", "string"),
                               ("life_history", "string"), ("h0", "int64"))]},
        "diadromous-iucn-richness-hex": {
            "href": RI, "type": "application/x-parquet", "roles": ["data"], "created": C_RI,
            "title": "Diadromous species richness by H3 cell (IUCN ranges, resolution 5)",
            "description": "One row per resolution 5 cell with at least one species: 787,578 cells. Counts of species are per cell; adding them across cells counts a species once for every cell it covers, so for the number of species in an area use the species table. Native resolution 5, so there is no h8 column.",
            "h3:native_resolution": 5, "h3:parent_resolutions": [0],
            "table:columns": [{"name": n, "type": t} for n, t in
                              (("h5", "uint64"), ("species", "int64"), ("fish", "int64"), ("shrimp", "int64"),
                               ("snail", "int64"), ("amphidromous", "int64"), ("anadromous", "int64"),
                               ("catadromous", "int64"), ("h0", "int64"))]},
        "diadromous-species-csv": {
            "href": CSV, "type": "text/csv", "roles": ["metadata"], "created": C_CSV,
            "title": "Annotated diadromous species list (898 names)",
            "description": "The species list as compiled, one row per name, with how each name was matched to the GBIF Backbone and IUCN 2025 and links to both.",
            "table:columns": [{"name": c["name"], "type": c["type"]} for c in COLS[13:]]},
    },
}
json.dump(col, open(f"{OUT}/stac-collection.json", "w"), indent=2, ensure_ascii=False)

README = f"""# {TITLE}

{DESC}

## Files

| File | Contents |
|---|---|
| `{SP}` | One row per species and resolution 5 cell |
| `{RI}` | One row per cell: species counts by group and life history |
| `{CSV}` | The annotated species list |

## DuckDB

```sql
INSTALL httpfs; LOAD httpfs;
SELECT taxon, life_history, COUNT(DISTINCT id_no) AS species
FROM read_parquet('{SP}') GROUP BY ALL ORDER BY ALL;
```

These tables have no vector tiles; map them from the H3 cells (for example with deck.gl's H3HexagonLayer on `h5`).

## Columns

| Column | Description |
|---|---|
""" + "\n".join(f"| `{c['name']}` | {c['description']} |" for c in COLS) + "\n"
open(f"{OUT}/README.md", "w").write(README)
print("wrote collection,", len(COLS), "columns; created", CREATED)
