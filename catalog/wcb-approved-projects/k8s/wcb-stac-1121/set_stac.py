#!/usr/bin/env python3
"""Update the live wcb-approved-projects collection for the #1121 refresh, in place.

    python3 set_stac.py COLLECTION.json FACTS.json OBJECTS.json

FACTS.json holds the values measured on the published data (MCP queries, recorded in
BUILD.md). OBJECTS.json is `rclone lsjson` of the bucket objects, read by the job, so each
asset's `created` is the object's own time. Everything else on the live collection is kept.
"""
import datetime
import json
import sys

coll_path, facts_path, objects_path = sys.argv[1:]
c = json.load(open(coll_path))
F = json.load(open(facts_path))
OBJ = {o["Path"]: o for o in json.load(open(objects_path))}
BASE = "https://s3-west.nrp-nautilus.io/public-tpl/"


def created(key):
    return OBJ[key]["ModTime"][:19] + "Z"


def n(x):
    return f"{x:,}"


# --- collection text -------------------------------------------------------------------
c["description"] = (
    "California Wildlife Conservation Board (WCB) approved projects from the board's first "
    f"meeting in 1949 through {F['last_board_date_text']}: acquisitions, conservation easements, "
    "restoration grants, public-access grants and related transactions. "
    f"{n(F['records'])} records, one per WCB board action (ProjectID); ProjectID "
    f"{F['duplicate_pid']} appears twice as identical rows, as in the upstream file. "
    "Complements the TPL Conservation Almanac for California: WCB adds state-funded grants to "
    "local agencies, NGOs and private landowners, which PAD-US-derived sources largely lack.\n\n"
    f"Polygons are not always the project area: {n(F['disclaimer_records'])} records carry the "
    "CDFW note that the polygons do not represent the actual project area, and `Acres` may "
    "differ from the polygon's area. `dtmBoardAp` is the board approval date, not the date "
    "land was acquired or protected. The board often acts on the same land more than once "
    "(an acquisition, then later grants), so a site's records can overlap.\n\n"
    "Two tables help with that. `land.parquet` gives every record a `land_id` that groups the "
    f"board actions on the same land ({n(F['groups'])} groups; "
    f"{n(F['records_in_multi_record_groups'])} records share a group with another), and flags "
    "the records whose polygon is not the project area. `almanac-crosswalk.parquet` links "
    f"{n(F['crosswalk_groups'])} of those groups to {n(F['crosswalk_sites'])} Conservation "
    "Almanac sites (`tpl_id`) that cover mostly the same land.\n\n"
    "Every record is in the H3 hex asset, with the share of each cell it covers (`cover_frac`).\n\n"
    f"Source: CDFW BIOS dataset ds672, downloaded {F['access_date_text']} from "
    f"{F['download_url']} (served with Last-Modified {F['last_modified_text']}). The download "
    f"was {n(F['raw_size'])} bytes, SHA-256 "
    f"{F['sha256']}, staged for the build at s3://public-tpl/raw/wcb-approved-projects/ds672.zip "
    "and removed afterwards. CDFW publishes no edition label for this dataset."
)
c["extent"]["temporal"]["interval"] = [[F["first_board_date"], F["last_board_date"]]]
c["sci:citation"] = (
    "Wildlife Conservation Board. (n.d.). Wildlife Conservation Board (WCB) Approved Projects "
    "[ds672]. Calif. Dept. of Fish and Wildlife. Biogeographic Information and Observation "
    f"System (BIOS). Retrieved {F['access_date_text']} from "
    "https://data-cdfw.opendata.arcgis.com/datasets/CDFW::wildlife-conservation-board-wcb-approved-projects-ds672-1"
)
c["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

# --- column dictionary -----------------------------------------------------------------
cols = c["table:columns"]
byname = {x["name"]: x for x in cols}


def setdesc(name, text, **kw):
    byname[name]["description"] = text
    byname[name].update(kw)


def insert_after(after, col):
    if col["name"] in byname:
        byname[col["name"]].update(col)
        return
    i = next(i for i, x in enumerate(cols) if x["name"] == after)
    cols.insert(i + 1, col)
    byname[col["name"]] = col


setdesc("ProjectID", "WCB project identifier for one board action (up to 7 characters). "
        f"One row per board action, except ProjectID {F['duplicate_pid']}, which appears twice "
        "as identical rows.")
setdesc("dtmBoardAp", "WCB board approval date. This is the date the board approved the "
        "project, not the acquisition closing or protection date. "
        f"Range: {F['first_board_date'][:10]} to {F['last_board_date'][:10]}.")
setdesc("Program", f"WCB funding program name ({F['program_n']} distinct values, including "
        "one blank and one misspelling, 'Land Acquisiition Program', and one with a leading "
        f"space). Major programs: {F['program_top']}.", values=F["program_values"])
setdesc("PrimPurp", f"Primary purpose of the project ({F['primpurp_n']} distinct values, "
        f"including one blank). Top values: {F['primpurp_top']}.", values=F["primpurp_values"])
setdesc("County", "California county name (no 'County' suffix). Special values: 'Multiple' "
        f"({F['county_multiple']} projects spanning several counties), 'Statewide' "
        f"({F['county_statewide']} projects). Misspellings in the source data: 'San DIego' (1) "
        "and 'Mutiple' (1).")
setdesc("WCBFunding", "Dollars awarded by WCB for this project. Range: "
        f"{F['wcbfunding_range']}. One negative value (-$5,000) appears to be a correction or "
        "reversal entry.")
setdesc("TotalCost", f"Total project cost including partner and matching funds. Range: "
        f"{F['totalcost_range']}.")
setdesc("Acres", "Reported project acreage per WCB records. Range: "
        f"{F['acres_range']}. {F['acres_negative_text']} Records whose polygon is not the "
        "project area (`polygon_not_project_area` in land.parquet) can have an `Acres` value "
        "far from the polygon's area.")
setdesc("Comment", "Free text notes (up to 250 characters). "
        f"{n(F['disclaimer_records'])} rows contain the CDFW note 'Polygons do not represent "
        "actual project area'.")
insert_after("_cng_fid", {"name": "OBJECTID", "type": "int64",
             "description": "Row number in the CDFW source file. Not stable across CDFW releases; "
             "use ProjectID to identify a board action."})
insert_after("Shape_Leng", {"name": "Symbology", "type": "string",
             "description": "Category CDFW uses to colour projects on its own maps. It matches "
             f"`Function` on all but {F['symbology_mismatch']} record.",
             "values": F["function_values"]})

LAND_COLS = [
    {"name": "land_id", "type": "string",
     "description": "Identifier of a group of WCB board actions on the same land: the "
     "ProjectID of the group's largest record. Records whose polygons share at least 90% of "
     "the largest record's resolution-10 cells are in its group; a smaller record merely "
     "inside a larger one keeps its own group."},
    {"name": "is_anchor", "type": "boolean",
     "description": "True for the record that names its group (the largest). Both rows "
     f"of ProjectID {F['duplicate_pid']} are marked, as they are the same board action."},
    {"name": "anchor_share", "type": "double",
     "description": "Share of the anchor record's resolution-10 cells that this record also "
     "covers (1 for the anchor itself)."},
    {"name": "land_records", "type": "int64",
     "description": "Number of records in this record's land group."},
    {"name": "polygon_not_project_area", "type": "boolean",
     "description": "True when the record's `Comment` carries the CDFW note that its polygons "
     "do not represent the actual project area."},
]
XW_COLS = [
    {"name": "tpl_id", "type": "int32",
     "description": "Conservation Almanac site identifier (`tpl_id` in "
     "tpl/conservation-almanac-2024-sites)."},
    {"name": "shared_cells", "type": "int64",
     "description": "Number of resolution-10 cells covered by both the WCB land group and the "
     "Almanac site."},
    {"name": "share_of_land", "type": "double",
     "description": "Shared cells as a share of the WCB land group's cells."},
    {"name": "share_of_site", "type": "double",
     "description": "Shared cells as a share of the Almanac site's cells."},
]
for col in LAND_COLS + XW_COLS:
    if col["name"] not in byname:
        cols.append(col)
        byname[col["name"]] = col
    else:
        byname[col["name"]].update(col)

# --- assets ----------------------------------------------------------------------------
A = c["assets"]


def names(asset):
    return [x["name"] for x in asset["table:columns"]]


def add_after(asset, after, name, typ):
    tc = asset["table:columns"]
    if name not in names(asset):
        i = names(asset).index(after)
        tc.insert(i + 1, {"name": name, "type": typ})


for k in ("wcb-approved-projects-parquet", "wcb-approved-projects-pmtiles",
          "wcb-approved-projects-hex"):
    add_after(A[k], "_cng_fid", "OBJECTID", "int64")
    add_after(A[k], "Shape_Leng", "Symbology", "string")

for k, key in (("wcb-approved-projects-parquet", "wcb-approved-projects.parquet"),
               ("wcb-approved-projects-pmtiles", "wcb-approved-projects.pmtiles"),
               ("wcb-approved-projects-hex", None)):
    A[k]["created"] = created(key) if key else max(
        created(p) for p in OBJ if p.startswith("wcb-approved-projects/hex/"))

hexd = A["wcb-approved-projects-hex"]["description"]
A["wcb-approved-projects-hex"]["description"] = hexd.replace(
    "(Acres, Comment, County, Function, PrimGrante, PrimPurp, Program, ProjectID, Shape_Area, "
    "Shape_Length, TotalCost, Type, WCBFunding, dtmBoardAp)",
    "(Acres, Comment, County, Function, OBJECTID, PrimGrante, PrimPurp, Program, ProjectID, "
    "Shape_Area, Shape_Leng, Shape_Length, Symbology, TotalCost, Type, WCBFunding, dtmBoardAp)")

A["wcb-approved-projects-land"] = {
    "href": BASE + "wcb-approved-projects/land.parquet",
    "type": "application/x-parquet",
    "title": "WCB Approved Projects — land groups",
    "description": "One row per record of the GeoParquet (joined on `_cng_fid`), giving the "
    "land group it belongs to and whether its polygon is the project area. Count distinct "
    "`land_id` to count pieces of land rather than board actions:\n\n"
    "```sql\nSELECT COUNT(DISTINCT land_id) FROM read_parquet('" + BASE +
    "wcb-approved-projects/land.parquet')\n```",
    "roles": ["data"],
    "created": created("wcb-approved-projects/land.parquet"),
    "table:columns": [{"name": "_cng_fid", "type": "int64"},
                      {"name": "ProjectID", "type": "string"}]
    + [{"name": x["name"], "type": x["type"]} for x in LAND_COLS],
}
A["wcb-approved-projects-almanac-crosswalk"] = {
    "href": BASE + "wcb-approved-projects/almanac-crosswalk.parquet",
    "type": "application/x-parquet",
    "title": "WCB Approved Projects — crosswalk to Conservation Almanac sites",
    "description": "Pairs of a WCB land group (`land_id`, from the land-groups table) and a "
    "Conservation Almanac site (`tpl_id`) that cover mostly the same land: the cells they share "
    "are at least half of the group's cells and at least half of the site's, at resolution 10. "
    "A group or site with no pair here has no close counterpart in the other dataset.",
    "roles": ["data"],
    "created": created("wcb-approved-projects/almanac-crosswalk.parquet"),
    "table:columns": [{"name": "land_id", "type": "string"}]
    + [{"name": x["name"], "type": x["type"]} for x in XW_COLS],
}

# The considered default style (#1103); the one-colour style stays, no longer the default.
A["style-wcb-approved-projects"]["roles"] = ["style"]
A["style-wcb-approved-projects-function"] = F["style_asset"]
A["thumbnail"]["description"] = ("Preview drawn from the collection's default style "
                                 "style-wcb-approved-projects-function.")

json.dump(c, open(coll_path, "w"), indent=2, ensure_ascii=False)
print("ok")
