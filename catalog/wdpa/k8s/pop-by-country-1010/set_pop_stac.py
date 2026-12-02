"""#1010: add the people-in-protected-areas table and the population note to the LIVE
public-wdpa/wdpa collection. Figures measured 2026-11-29 (pop-run + pop-reduce).

    python3 set_pop_stac.py stac-collection.json
"""
import json
import sys

H = "https://s3-west.nrp-nautilus.io/public-wdpa/wdpa/people-in-protected-areas-by-country.parquet"
path = sys.argv[1]
c = json.load(open(path))
assert "wdpa-people-by-country-parquet" not in c["assets"], "already applied"

NOTE = (
    "\n\n**People living inside protected areas.** Use the table `wdpa-people-by-country-parquet` "
    "rather than adding population over hex cells. It counts GHS-POP 2020 people at the "
    "population grid's own ~90 m pixels, weighted by the share of each pixel inside the dissolved "
    "protected areas, per country and for the world: 236.0 million inside WDPA or WD-OECM sites, "
    "212.6 million with Protected Planet's filters. Population summed over the resolution 9 hex "
    "with `cover_frac` comes out about 6% higher, because people are denser just outside protected "
    "area boundaries than just inside, and a cell's share of area is not its share of people. "
    "Boundaries are themselves only accurate to roughly that degree: moving every boundary by 90 m "
    "changes the total by about 7% to 15%. Published figures can differ for other reasons too. "
    "Fajardo et al. (2026) report 396 million, from WDPA August 2024 with point sites and "
    "supplementary data for China and India, counting 25 km² cells that are at least half "
    "protected; that cell rule alone gives 261.4 million on this data.")
c["description"] += NOTE

cols = [
    ("country", "string", "ISO 3166-1 alpha-2 code of the country holding the pixel (Overture land boundaries); WORLD for the world total; empty for coastal pixels whose centre lies outside every land boundary."),
    ("country_name", "string", "Country name (English)."),
    ("total", "double", "All people in the country (GHS-POP 2020)."),
    ("exact_wdpa", "double", "People inside WDPA sites (all statuses), weighting each ~90 m pixel by its share inside the sites."),
    ("exact_oecm", "double", "People inside WD-OECM sites, weighted the same way."),
    ("exact_union", "double", "People inside WDPA or WD-OECM sites, each person counted once."),
    ("exact_union_pp", "double", "As exact_union, with Protected Planet's filters: Proposed sites and UNESCO-MAB Biosphere Reserves left out."),
    ("paper_union", "double", "People in 25 km² cells (5 km Mollweide grid) at least half covered by WDPA or WD-OECM sites, counted in full: the rule of Fajardo et al. (2026), for comparison."),
    ("paper_union_pp", "double", "As paper_union, with Protected Planet's filters."),
]
names = {x["name"] for x in c["table:columns"]}
for n, t, d in cols:
    assert n not in names, n
    c["table:columns"].append({"name": n, "type": t, "description": d})
c["assets"]["wdpa-people-by-country-parquet"] = {
    "href": H, "type": "application/x-parquet", "roles": ["data"],
    "title": "People living inside protected areas, by country (GHS-POP 2020)",
    "description": "One row per country plus a WORLD row: people inside WDPA, WD-OECM and both, counted at the population grid's ~90 m pixels, with and without Protected Planet's filters, and by the 25 km² cell rule of Fajardo et al. (2026) for comparison. A lookup table, with no geometry.",
    "table:columns": [{"name": n, "type": t} for n, t, _ in cols],
}
json.dump(c, open(path, "w"), indent=2, ensure_ascii=False)
print("ok")
