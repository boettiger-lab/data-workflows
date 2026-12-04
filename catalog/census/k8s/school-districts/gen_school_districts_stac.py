#!/usr/bin/env python3
"""Write the STAC collections for public-census/census-2026/{unsd,elsd,scsd} (#1114).

    gen_school_districts_stac.py OUTDIR STATS.json

Writes OUTDIR/<layer>/collection.json and OUTDIR/<layer>/README.md, local files only; the
publish job uploads them (AGENTS.md Hard Boundary 1). STATS.json holds what was measured on the
built files through duckdb-geo and from the live checksums:

    {"<layer>": {"hex_rows": N, "hex_cells": N, "files": N, "bbox": [x0, y0, x1, y1],
                 "pq": [bytes, "created"], "pm": [bytes, "created"], "hex_created": "..."}}

Code meanings are from the TIGER/Line 2024 technical documentation (section 4.17, Appendix A
and P), the Census functional-status code list and the 2025 MTFCC list. The documentation
defines only SDTYP A (pseudo-school district); B-E are left undefined rather than guessed.
"""
import json
import sys
from pathlib import Path

S3 = "https://s3-west.nrp-nautilus.io"
BASE = f"{S3}/public-census/census-2026"
TIGER = "https://www2.census.gov/geo/tiger/TIGER2026"
LANDING = "https://www.census.gov/geographies/mapping-files/time-series/geo/tiger-line-file.html"
TECHDOC = ("https://www.census.gov/programs-surveys/geography/technical-documentation/"
           "complete-technical-documentation/tiger-geo-line.html")
ACCESSED = "2026-12-02"

LAYERS = {
    "unsd": dict(
        lea="UNSDLEA", n=10801, files=56,
        kind="unified", title="Unified School Districts",
        what=("Unified school districts provide education to children of all school ages, "
              "kindergarten (or pre-kindergarten) through grade 12. Where a unified district "
              "exists there is generally no separate elementary or secondary district; Hawaii and "
              "New York City are each one unified district. The 19 districts named 'School District "
              "Not Defined' (LEA code 99997) are land or water where the state defines no school "
              "district."),
        mtfcc=("G5420", "Unified School District Tabulation Area: officials provide public "
                        "educational services for all grade levels")),
    "elsd": dict(
        lea="ELSDLEA", n=2030, files=25,
        kind="elementary", title="Elementary School Districts",
        what=("Elementary school districts provide education to the lower grades. Where an "
              "elementary district is financially responsible only for lower grades, a secondary "
              "district (census-2026/scsd) covers the upper grades of the same area; where it is "
              "responsible through grade 12, there is no secondary district. Elementary and "
              "secondary districts therefore overlap each other, and neither overlaps the unified "
              "districts (census-2026/unsd)."),
        mtfcc=("G5400", "Elementary School District Tabulation Area: officials provide public "
                        "elementary grade-level educational services")),
    "scsd": dict(
        lea="SCSDLEA", n=472, files=19,
        kind="secondary", title="Secondary School Districts",
        what=("Secondary school districts provide education to the upper grades, over the same "
              "areas as the elementary districts (census-2026/elsd) whose financial responsibility "
              "stops short of grade 12. They overlap those elementary districts and do not overlap "
              "the unified districts (census-2026/unsd)."),
        mtfcc=("G5410", "Secondary School District Tabulation Area: officials provide public "
                        "secondary grade-level educational services")),
}

GRADES = {"PK": "pre-kindergarten", "KG": "kindergarten", "05": "grade 5", "06": "grade 6",
          "07": "grade 7", "08": "grade 8", "09": "grade 9", "12": "grade 12"}
# measured per layer (duckdb-geo, 2026-12-02)
LOGRADE = {"unsd": ["KG", "PK"], "elsd": ["KG", "PK"], "scsd": ["06", "07", "09"]}
HIGRADE = {"unsd": ["12"], "elsd": ["05", "06", "08", "12"], "scsd": ["12"]}
SDTYP = {"unsd": ["A", "B", "C", "D", "E"], "elsd": ["A", "B", "E"], "scsd": ["A"]}
FUNCSTAT = [("E", "active government providing special-purpose functions"),
            ("F", "fictitious entity created to fill the Census Bureau geographic hierarchy")]
GRADE_NOTE = ("Grades are those the district is financially responsible for, which may be wider "
              "than the grades it operates: a district that runs kindergarten to grade 8 and pays "
              "a neighbour to teach grades 9-12 is recorded as KG-12.")
STYLE = {
    "unsd": dict(stem="unsd", column=None,
                 why=("Every unified district covers the full grade range and the other attributes "
                      "are names and identifiers, so the map draws the district boundaries.")),
    "elsd": dict(stem="elsd-HIGRADE", column="HIGRADE",
                 why=("The highest grade an elementary district is responsible for shows where a "
                      "secondary district takes over and where the elementary district runs through "
                      "grade 12.")),
    "scsd": dict(stem="scsd-LOGRADE", column="LOGRADE",
                 why=("The lowest grade a secondary district is responsible for shows where it "
                      "starts: grade 6, 7 or 9.")),
}


def coded(desc, pairs):
    return desc + " Values: " + ", ".join(f"{k}={v}" for k, v in pairs) + ".", [k for k, _ in pairs]


def columns(layer, cfg):
    sdtyp = [(c, "pseudo-school district created by the Census Bureau to allocate children "
                 "between districts that share financial responsibility" if c == "A" else
              "school district type not defined in the TIGER/Line documentation")
             for c in SDTYP[layer]]
    return [
        ("_cng_fid", "int64", "Feature ID assigned during conversion, one per district.", None),
        ("OGC_FID", "int64", "Row number in the source shapefile.", None),
        ("STATEFP", "string", "State FIPS code (2 digits).", None),
        (cfg["lea"], "string", "Local education agency code (5 digits) used by the U.S. Department "
                               "of Education, unique within a state. 99997 marks land or water where "
                               "the state defines no school district.", None),
        ("GEOID", "string", f"Geographic identifier: STATEFP followed by {cfg['lea']}. Unique per "
                            "row; matches the NCES district ID (LEAID).", None),
        ("GEOIDFQ", "string", "Fully qualified geographic identifier.", None),
        ("NAME", "string", "School district name, including its description (for example "
                           "'Los Angeles Unified School District').", None),
        ("LSAD", "string", *coded("Legal or statistical area description code. School districts "
                                  "carry no separate description.", [("00", "none")])),
        ("LOGRADE", "string", *coded("Lowest grade the district is financially responsible for. "
                                     + GRADE_NOTE, [(g, GRADES[g]) for g in LOGRADE[layer]])),
        ("HIGRADE", "string", *coded("Highest grade the district is financially responsible for. "
                                     + GRADE_NOTE, [(g, GRADES[g]) for g in HIGRADE[layer]])),
        ("MTFCC", "string", *coded("MAF/TIGER feature class code.", [cfg["mtfcc"]])),
        ("SDTYP", "string", *coded("School district type. Null for a regular school district.",
                                   sdtyp)),
        ("FUNCSTAT", "string", *coded("Functional status.", FUNCSTAT)),
        ("ALAND", "int64", "Land area of the district in square metres.", None),
        ("AWATER", "int64", "Water area of the district in square metres.", None),
        ("INTPTLAT", "string", "Latitude of the district's internal point.", None),
        ("INTPTLON", "string", "Longitude of the district's internal point.", None),
        ("geom", "geometry", "District boundary in WGS84 (OGC:CRS84).", None),
        ("bbox", "struct", "Bounding box of the district (xmin, ymin, xmax, ymax), for fast "
                           "spatial filtering.", None),
        ("h11", "uint64", "H3 cell ID at resolution 11 (about 0.002 square kilometres).", None),
        ("h10", "uint64", "H3 cell ID at resolution 10 (about 0.015 square kilometres).", None),
        ("h9", "uint64", "H3 cell ID at resolution 9 (about 0.1 square kilometres).", None),
        ("h8", "uint64", "H3 cell ID at resolution 8 (about 0.74 square kilometres).", None),
        ("h0", "int64", "H3 cell ID at resolution 0, used as the partition key for "
                        "hive-partitioned reads.", None),
    ]


TILE = {"int64": "Number", "string": "String"}
H3 = ("h11", "h10", "h9", "h8", "h0")


def collection(layer, cfg, st, raw):
    cols = columns(layer, cfg)
    attrs = [c for c in cols if c[0] not in ("geom", "bbox") + H3]
    stem = f"{BASE}/{layer}"
    style = STYLE[layer]
    dic = []
    for name, typ, desc, values in cols:
        col = {"name": name, "type": typ, "description": desc}
        if values:
            col["values"] = values
        dic.append(col)
    raw_path, raw_size, raw_sha = raw
    ex_sql = (f"SELECT NAME, LOGRADE, HIGRADE FROM read_parquet('{stem}.parquet')\n"
              "WHERE STATEFP = '06' ORDER BY NAME;")
    desc = (
        f"{cfg['title']} for the 2025-2026 school year from the US Census Bureau's 2026 TIGER/Line "
        f"shapefiles: {cfg['n']:,} districts from {cfg['files']} state and territory files, the full "
        "set the Census Bureau publishes. The Census Bureau collects these boundaries each year from "
        "state education officials to estimate school-age children in poverty for Title I funding.\n\n"
        f"{cfg['what']}\n\n"
        "```sql\n-- California districts\n" + ex_sql + "\n```\n\n"
        f"Provenance: Census TIGER/Line 2026, {TIGER}/{layer.upper()}/ (accessed {ACCESSED}); "
        f"the {cfg['files']} state zips ({raw_size:,} bytes in all) were staged at {raw_path} for "
        f"the build. The SHA-256 of each zip is listed in {stem}/source-SHA256SUMS.txt, whose own "
        f"SHA-256 is {raw_sha}.")
    return {
        "type": "Collection", "stac_version": "1.1.0", "id": f"census/census-2026/{layer}",
        "title": f"US Census 2026 {cfg['title']}",
        "description": desc,
        "license": "public-domain",
        "keywords": ["school districts", f"{cfg['kind']} school districts", "education", "Census",
                     "TIGER/Line", "United States", "NCES"],
        "providers": [
            {"name": "U.S. Census Bureau", "roles": ["producer", "licensor"], "url": LANDING},
            {"name": "Boettiger Lab", "roles": ["processor", "host"],
             "url": "https://boettigerlab.berkeley.edu"},
        ],
        "sci:citation": (f'U.S. Census Bureau, "tl_2026_<state>_{layer}," TIGER/Line Shapefiles, '
                         f"2026, <{TIGER}/{layer.upper()}/>. Accessed {ACCESSED}."),
        "stac_extensions": [
            "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json",
            "https://stac-extensions.github.io/web-map-links/v1.3.0/schema.json",
            "https://stac-extensions.github.io/table/v1.2.0/schema.json",
            "https://stac-extensions.github.io/scientific/v1.0.0/schema.json",
            "https://stac-extensions.github.io/vector/v0.1.0/schema.json",
            "https://stac-extensions.github.io/file/v2.1.0/schema.json",
            "https://schemas.portolan-sdi.org/incubating/partition/v1.0.0/schema.json",
            "https://stac-extensions.github.io/storage/v2.0.0/schema.json",
        ],
        "extent": {"spatial": {"bbox": [st["bbox"]]},
                   "temporal": {"interval": [["2025-07-01T00:00:00Z", "2026-06-30T23:59:59Z"]]}},
        "created": st["pq"][1], "updated": st["hex_created"],
        "partition:scheme": "hive", "partition:strategy": "h3",
        "partition:keys": [{"name": "h0", "type": "int64", "description": "H3 resolution-0 cell id"}],
        "partition:glob": f"s3://public-census/census-2026/{layer}/hex/h0=*/data_0.parquet",
        "partition:file_count": st["files"],
        "storage:schemes": {"nrp": {"type": "custom-s3", "platform": S3, "bucket": "public-census"}},
        "table:columns": dic,
        "assets": {
            f"{layer}-parquet": {
                "href": f"{stem}.parquet", "type": "application/vnd.apache.parquet",
                "roles": ["data"], "title": f"{cfg['title']} 2026 — GeoParquet",
                "description": f"One row per district ({cfg['n']:,} rows).",
                "created": st["pq"][1], "file:size": st["pq"][0], "file:checksum": st["pq"][2],
                "table:row_count": cfg["n"],
                "table:columns": [{"name": n, "type": t} for n, t, _, _ in cols if n not in H3],
            },
            f"{layer}-pmtiles": {
                "href": f"{stem}.pmtiles", "type": "application/vnd.pmtiles",
                "roles": ["data", "visual"], "title": f"{cfg['title']} 2026 — PMTiles",
                "description": "Vector tiles of the district boundaries for web maps.",
                "created": st["pm"][1], "file:size": st["pm"][0], "file:checksum": st["pm"][2],
                "vector:layers": [layer],
                "table:columns": [{"name": n, "type": TILE[t]} for n, t, _, _ in attrs],
            },
            f"{layer}-hex": {
                "href": f"{stem}/hex/h0=*/data_0.parquet", "type": "application/vnd.apache.parquet",
                "roles": ["data"], "title": f"{cfg['title']} 2026 — H3 hex (resolution 11)",
                "description": (
                    f"One row per (district, H3 resolution 11 cell): {st['hex_rows']:,} rows over "
                    f"{st['hex_cells']:,} distinct cells, with parent cells at resolutions 10, 9, 8 "
                    "and 0 for joining to coarser data. A cell is assigned to the district that "
                    "contains its centre." + (
                        f" Where upstream boundaries overlap slightly, {st['hex_rows'] - st['hex_cells']:,} "
                        "cells belong to two districts, so count distinct h11 for area."
                        if st["hex_rows"] > st["hex_cells"] else "") + " Every attribute of a district, ALAND and AWATER included, "
                    "is repeated on every cell the district covers, so deduplicate by _cng_fid or "
                    "GEOID before summing them.\n\n"
                    "```sql\n-- district land area, once per district\n"
                    f"SELECT SUM(ALAND) / 1e6 AS land_km2 FROM (SELECT DISTINCT _cng_fid, ALAND\n"
                    f"  FROM read_parquet('{stem}/hex/h0=*/data_0.parquet') WHERE STATEFP = '06');\n"
                    "```"),
                "created": st["hex_created"],
                "h3:native_resolution": 11, "h3:parent_resolutions": [10, 9, 8, 0],
                "table:row_count": st["hex_rows"],
                "table:columns": [{"name": n, "type": t} for n, t, _, _ in cols
                                  if n not in ("geom", "bbox")],
            },
            f"style-{style['stem']}": {
                "href": f"{stem}/styles/{style['stem']}.json",
                "type": "application/vnd.mapbox.style+json",
                "title": (f"{cfg['title']} by {style['column']}" if style["column"]
                          else f"{cfg['title']} boundaries"),
                "description": style["why"], "roles": ["style", "default"],
            },
            "thumbnail": {"href": f"{stem}/thumbnail.png", "type": "image/png",
                          "roles": ["thumbnail"], "title": "Map thumbnail",
                          "description": "Preview of the default style."},
        },
        "links": [
            {"rel": "self", "href": f"{stem}/collection.json", "type": "application/json"},
            {"rel": "root", "href": f"{S3}/public-data/stac/catalog.json", "type": "application/json"},
            {"rel": "parent", "href": "../../catalog.json", "type": "application/json"},
            {"rel": "describedby", "href": "./README.md", "type": "text/markdown"},
            {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown", "title": "Agent guide"},
            {"rel": "via", "href": LANDING, "type": "text/html",
             "title": "Census TIGER/Line shapefiles"},
            {"rel": "about", "href": TECHDOC, "type": "text/html",
             "title": "TIGER/Line technical documentation"},
            {"rel": "license", "href": "https://www.usa.gov/government-works",
             "title": "U.S. Government Works"},
            {"rel": "pmtiles", "href": f"{stem}.pmtiles", "type": "application/vnd.pmtiles",
             "title": f"{cfg['title']} 2026", "pmtiles:layers": [layer]},
        ],
    }


def readme(layer, cfg, st):
    stem = f"{BASE}/{layer}"
    return f"""# US Census 2026 {cfg['title']}

{cfg['n']:,} {cfg['kind']} school district boundaries for the 2025-2026 school year, from the US
Census Bureau's 2026 TIGER/Line shapefiles (all states and territories). Public domain (U.S.
Government work).

{cfg['what']}

| File | Use |
|---|---|
| [`{layer}.parquet`]({stem}.parquet) | GeoParquet, one row per district |
| [`{layer}.pmtiles`]({stem}.pmtiles) | Vector tiles, layer `{layer}` |
| `{layer}/hex/h0=*/data_0.parquet` | H3 resolution 11 (parents 10, 9, 8, 0), one row per district and cell |

## DuckDB

```sql
INSTALL spatial; LOAD spatial;
SELECT NAME, GEOID, LOGRADE, HIGRADE
FROM read_parquet('{stem}.parquet')
WHERE STATEFP = '06';
```

The hex files repeat a district's attributes on every cell it covers; deduplicate by `_cng_fid`
before summing `ALAND` or `AWATER`.

## MapLibre GL JS

The PMTiles `source-layer` is **`{layer}`**.

```js
import {{ Protocol }} from "pmtiles";
maplibregl.addProtocol("pmtiles", new Protocol().tile);
map.addSource("{layer}", {{ type: "vector", url: "pmtiles://{stem}.pmtiles" }});
map.addLayer({{
  id: "{layer}-outline", type: "line", source: "{layer}", "source-layer": "{layer}",
  paint: {{ "line-color": "#2b6cb0", "line-width": 1 }}
}});
```

## Source

U.S. Census Bureau, TIGER/Line Shapefiles 2026, {TIGER}/{layer.upper()}/ (accessed {ACCESSED}).
Grade ranges are those each district is financially responsible for, which can be wider than
the grades it operates. Field definitions: [TIGER/Line technical documentation]({TECHDOC}).
"""


def main(outdir, stats_path):
    stats = json.load(open(stats_path))
    for layer, cfg in LAYERS.items():
        if layer not in stats:
            continue
        st = stats[layer]
        d = Path(outdir) / layer
        d.mkdir(parents=True, exist_ok=True)
        doc = collection(layer, cfg, st, st["raw"])
        (d / "collection.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        (d / "README.md").write_text(readme(layer, cfg, st))


if __name__ == "__main__":
    main(*sys.argv[1:3])
