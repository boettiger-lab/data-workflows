#!/usr/bin/env python3
"""Rebuild the diadromous species layer from J. C. F. Chan's corrected list (#1083).

Port of SchmidtDSE/coasts analysis/diadromous-species (match_names.py, iucn_layer.py,
annotate_list.py at 43604e5), with the corrections Chan returned on 2026-11-30 and the scope
recorded on #1083 that day:
  - his 100 snail rows replace the original 233 (the original rows still carry the old
    annotation columns, which is how they are told apart);
  - Rhinogobius sp. and Schismatogobius sp. are dropped;
  - his name answers are applied for matching (NAMES below), and the four names he confirmed as
    valid (VALID) are matched to IUCN only under their own name;
  - the 12 Septaria and Smaragdia rows labelled Teredinidae get family Neritidae;
  - ranges count where extant or probably extant (presence 1, 2) and native or reintroduced
    (origin 1, 2), as before.

GBIF matches use api.gbif.org/v1/species/match (strict) with a class or phylum hint for the
list's taxon, so a name shared with another group (Septaria is also a shipworm genus) resolves
to the right one.

  python3 rebuild_list.py CHAN_CSV OUT_DIR [--no-cells]
Writes OUT_DIR/species.csv (the annotated list), and unless --no-cells,
OUT_DIR/iucn/species/hex/h0=*/data_0.parquet and OUT_DIR/iucn/richness/hex/h0=*/data_0.parquet
(OUT_DIR may be an s3:// prefix for the parquet; species.csv is always written locally to
LOCAL_OUT, default /work/out).
"""
import concurrent.futures as cf
import csv
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

import duckdb

S3 = os.environ.get("IUCN_BASE", "s3://public-iucn")
IUCN_INDEX = f"{S3}/iucn-ranges-2025/species-h0-index.parquet"
IUCN_HEX = f"{S3}/iucn-ranges-2025/hex"
TAXONOMY = f"{S3}/taxonomy/iucn-taxonomy.parquet"
GBIF = "https://www.gbif.org/species/"
PRESENCE = {3: "possibly extant only", 4: "possibly extinct", 5: "extinct", 6: "presence uncertain"}
HINT = {"Snail": {"class": "Gastropoda"}, "Shrimp": {"class": "Malacostraca"}, "Fish": {"phylum": "Chordata"}}

# Spelling corrections from the first pass (coasts match_names.py, each an exact GBIF match).
CORRECTIONS = {
    "Acantrogobius caninus": "Acentrogobius caninus", "Clupea harangus": "Clupea harengus",
    "Colia ectenes": "Coilia ectenes", "Gerres seifer": "Gerres setifer", "Khulia salelea": "Kuhlia salelea",
    "Khulia sauvagii": "Kuhlia sauvagii", "Liza macrolepsis": "Liza macrolepis", "Liza rumadu": "Liza ramada",
    "Sicyopus zosterophorum": "Sicyopus zosterophorus", "Stenogobius gramnepomus": "Stenogobius gymnopomus",
    "Taenoides buchanani": "Taenioides buchanani", "Taenoides cirratus": "Taenioides cirratus",
    "Thryssa hamaltonii": "Thryssa hamiltonii"}
# Chan's answers (2026-11-30): the name to match, and his authority.
NAMES = {
    "Stenogobius fasciatus": ("Ctenogobius fasciatus", "a misspelling of Ctenogobius fasciatus"),
    "Cephalocassia jatia": ("Arius jatius", "Arius jatius is the valid name (Eschmeyer's Catalog)"),
    "Cochlefelis burmanica": ("Arius burmanicus", "Arius burmanicus is the valid name (Eschmeyer's Catalog)"),
    "Hemiarius sona": ("Pseudosciades sona", "Pseudosciades sona is the valid name (Eschmeyer's Catalog)"),
    "Carangaoides malabaricus": ("Platycaranx malabaricus", "Platycaranx malabaricus is the current name (Eschmeyer's Catalog)"),
    "Liza melinoptera": ("Chelon melinopterus", "Chelon melinopterus is the current name"),
    "Valamugil buchanani": ("Moolgarda tade", "a synonym of Moolgarda tade"),
}
VALID = {"Plicofollis tenuispinis": "valid as written (Eschmeyer's Catalog)",
         "Awaous transandeanus": "valid as written (Eschmeyer's Catalog)",
         "Potimirim brasiliana": "valid as written (DecaNet)",
         "Macrobrachium ustulatum": "valid as written (DecaNet)"}
# The list's own name, spelling-corrected, for names Chan updated: IUCN may still file the range
# under it (Carangoides malabaricus), so it is tried after his name.
PRIOR = {"Carangaoides malabaricus": "Carangoides malabaricus", "Cephalocassia jatia": "Cephalocassis jatia"}
DROP = {"Rhinogobius sp.", "Schismatogobius sp."}
ANNOT = ["matched_name", "name_status", "iucn_range", "iucn_name", "iucn_id", "match_evidence",
         "gbif_record", "gbif_accepted_record", "iucn_assessment"]


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip())


def lh_group(s):
    s = s.lower()
    return "amphidromous" if "amphidromous" in s else "anadromous" if "anadromous" in s else "catadromous"


def gbif_match(queries, cache):
    """queries: {key: (name, hint-dict)} -> {key: response}; cache keyed the same way."""
    todo = [k for k in queries if k not in cache]

    def one(k):
        name, hint = queries[k]
        u = "https://api.gbif.org/v1/species/match?" + urllib.parse.urlencode({"name": name, "strict": "true", **hint})
        for _ in range(4):
            try:
                return k, json.load(urllib.request.urlopen(u, timeout=30))
            except Exception:
                pass
        return k, None

    with cf.ThreadPoolExecutor(8) as ex:
        for k, r in ex.map(one, todo):
            if r is not None:
                cache[k] = r
    missing = [k for k in queries if k not in cache]
    assert not missing, f"GBIF gave no answer for {len(missing)} names, e.g. {missing[:5]}"
    return {k: cache[k] for k in queries}


def fits(taxon, r):
    if not r.get("usageKey"):
        return True
    return {"Snail": r.get("class") == "Gastropoda", "Shrimp": r.get("class") == "Malacostraca",
            "Fish": r.get("phylum") == "Chordata"}.get(taxon, True)


def connect():
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL h3 FROM community; LOAD h3")
    if S3.startswith("s3://"):
        con.execute(f"""CREATE SECRET (TYPE S3, KEY_ID '{os.environ.get("AWS_ACCESS_KEY_ID", "")}',
            SECRET '{os.environ.get("AWS_SECRET_ACCESS_KEY", "")}', ENDPOINT '{os.environ.get("AWS_S3_ENDPOINT", "rook-ceph-rgw-nautiluss3.rook")}',
            URL_STYLE 'path', USE_SSL false)""").fetchall()
    con.execute("SET http_retries = 10").fetchall()
    return con


def main(chan_csv, out, cells=True):
    local = Path(os.environ.get("LOCAL_OUT", "/work/out")); local.mkdir(parents=True, exist_ok=True)
    with open(chan_csv, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    orig_cols = [c for c in rows[0] if c not in ANNOT and c != "JC comments"]

    # --- the corrected list
    old_snails = [r for r in rows if r["Taxa"].strip() == "Snail" and r.get("name_status", "").strip()]
    keep = [r for r in rows if norm(r["Species"]) and r not in old_snails and norm(r["Species"]) not in DROP]
    dropped = [norm(r["Species"]) for r in rows if norm(r["Species"]) in DROP]
    fam_fixed = 0
    for r in keep:
        if r["Taxa"].strip() == "Snail" and r["Family"].strip() == "Teredinidae":
            r["Family"] = "Neritidae"; fam_fixed += 1
    tc = Counter(r["Taxa"].strip() for r in keep)
    print(f"list: {len(rows)} rows in; dropped {len(old_snails)} old snail rows, {len(dropped)} genus-only {dropped}; "
          f"family fixed on {fam_fixed}; kept {len(keep)} {dict(tc)}", flush=True)
    assert len(old_snails) == 233 and tc["Snail"] == 100 and fam_fixed == 12 and len(dropped) == 2

    sp = {}
    for r in keep:
        n = norm(r["Species"])
        s = sp.setdefault(n, {"name": n, "taxon": r["Taxa"].strip(), "lh": set()})
        s["lh"].add(r["Life history"].strip().lower())
    for s in sp.values():
        s["group"] = lh_group("; ".join(sorted(s["lh"])))
        s["matched"], s["why"] = (NAMES[s["name"]] if s["name"] in NAMES
                                  else (CORRECTIONS[s["name"]], "spelling corrected") if s["name"] in CORRECTIONS
                                  else (s["name"], None))
        s["valid_as_written"] = VALID.get(s["name"])

    con = connect()
    iucn = con.execute(f"SELECT DISTINCT id_no, sci_name FROM read_parquet('{IUCN_INDEX}')").fetchall()
    by_sci = {}
    for i, n in iucn:
        by_sci.setdefault(n, min(i, by_sci.get(n, i)))
    cache = {}
    q = {f"{s['taxon']}|{s['matched']}": (s["matched"], HINT[s["taxon"]]) for s in sp.values()}
    gm = gbif_match(q, cache)
    for s in sp.values():
        r = gm[f"{s['taxon']}|{s['matched']}"]
        s["gbif"] = r if fits(s["taxon"], r) else {"matchType": "HOMONYM", **{k: r.get(k) for k in ("scientificName", "usageKey", "class", "family")}}
    # IUCN names in the genera of the list's names and accepted names, matched to GBIF the same way
    genera = {}
    for s in sp.values():
        for n in (s["matched"], s["gbif"].get("species")):
            if n:
                genera.setdefault(n.split(" ")[0], s["taxon"])
    cand = {f"{genera[n.split(' ')[0]]}|{n}": (n, HINT[genera[n.split(' ')[0]]])
            for n in by_sci if n.split(" ")[0] in genera}
    im = gbif_match(cand, cache)
    key_names = {}
    for k, r in im.items():
        if r.get("speciesKey") and fits(k.split("|")[0], r):
            key_names.setdefault(r["speciesKey"], set()).add(k.split("|", 1)[1])

    for s in sp.values():
        g = s["gbif"]; acc = g.get("species"); akey = g.get("speciesKey")
        by_name = by_sci.get(s["matched"]) or by_sci.get(PRIOR.get(s["name"], s["name"]))
        by_acc = None if s["valid_as_written"] else by_sci.get(acc)
        syn = sorted(key_names.get(akey, set())) if (akey and not s["valid_as_written"]) else []
        by_key = min((by_sci[n] for n in syn), default=None)
        s["iucn_id"] = by_name or by_acc or by_key
        s["iucn_how"] = "name" if by_name else "accepted name" if by_acc else "iucn synonym" if by_key else None
        s["iucn_name"] = next((n for i, n in iucn if i == s["iucn_id"]), None) if s["iucn_id"] else None

    # one row per IUCN id: taxon and life-history group from the first list name (as before)
    ids = {}
    for s in sorted(sp.values(), key=lambda s: (s["taxon"], s["name"])):
        if s["iucn_id"]:
            ids.setdefault(s["iucn_id"], (s["taxon"], s["group"], s["iucn_name"]))
    con.execute("CREATE TABLE ids (id_no BIGINT, taxon VARCHAR, life_history VARCHAR, sci_name VARCHAR)").fetchall()
    con.executemany("INSERT INTO ids VALUES (?, ?, ?, ?)", [[k, *v] for k, v in ids.items()])
    h0s = [r[0] for r in con.execute(f"SELECT DISTINCT h0 FROM read_parquet('{IUCN_INDEX}') WHERE id_no IN (SELECT id_no FROM ids)").fetchall()]
    files = [f"{IUCN_HEX}/h0={h}/data_0.parquet" for h in h0s]
    con.execute("CREATE TABLE codes AS SELECT DISTINCT id_no, presence, origin FROM read_parquet(?) WHERE id_no IN (SELECT id_no FROM ids)", [files]).fetchall()
    usable = {r[0] for r in con.execute("SELECT DISTINCT id_no FROM codes WHERE presence IN (1,2) AND origin IN (1,2)").fetchall()}
    why = {}
    for i in set(ids) - usable:
        c = con.execute("SELECT presence, origin FROM codes WHERE id_no = ?", [i]).fetchall()
        if any(p in (1, 2) for p, _ in c):
            why[i] = "no: origin uncertain" if all(o not in (1, 2) for p, o in c if p in (1, 2)) else "no: introduced only"
        else:
            why[i] = "no: " + (", ".join(sorted({PRESENCE.get(p, f"presence {p}") for p, _ in c})) or "no cells")
    assess = dict(con.execute(f"SELECT sis_taxon_id, latest_assessment_id FROM read_parquet('{TAXONOMY}') WHERE sis_taxon_id IN (SELECT id_no FROM ids)").fetchall())

    tally = Counter((s["taxon"], s["iucn_id"] in usable) for s in sp.values())
    print("names by taxon, with a counted IUCN range:", dict(tally), flush=True)
    print(f"IUCN species: matched {len(ids)}, with counted cells {len(usable)} "
          f"{dict(Counter(ids[i][0] for i in usable))}", flush=True)

    if cells:
        con.execute(f"""CREATE TABLE cells AS SELECT DISTINCT h5, id_no FROM read_parquet(?)
                        WHERE id_no IN (SELECT id_no FROM ids) AND presence IN (1,2) AND origin IN (1,2)""", [files]).fetchall()
        con.execute("""CREATE TABLE species_t AS SELECT c.h5::UBIGINT AS h5, c.id_no, i.sci_name, i.taxon, i.life_history,
                       h3_cell_to_parent(c.h5::UBIGINT, 0)::BIGINT AS h0 FROM cells c JOIN ids i USING (id_no)""").fetchall()
        con.execute("""CREATE TABLE richness_t AS SELECT h5, count(*) AS species,
              count(*) FILTER (WHERE taxon='Fish') AS fish, count(*) FILTER (WHERE taxon='Shrimp') AS shrimp,
              count(*) FILTER (WHERE taxon='Snail') AS snail,
              count(*) FILTER (WHERE life_history='amphidromous') AS amphidromous,
              count(*) FILTER (WHERE life_history='anadromous') AS anadromous,
              count(*) FILTER (WHERE life_history='catadromous') AS catadromous, any_value(h0) AS h0
              FROM species_t GROUP BY h5""").fetchall()
        for t, name in (("species_t", "species"), ("richness_t", "richness")):
            con.execute(f"""COPY (SELECT * FROM {t} ORDER BY h0, h5) TO '{out}/iucn/{name}/hex'
                (FORMAT PARQUET, COMPRESSION ZSTD, PARTITION_BY (h0), WRITE_PARTITION_COLUMNS true,
                 OVERWRITE_OR_IGNORE true, FILENAME_PATTERN 'data_{{i}}')""").fetchall()
        print(con.execute("""SELECT (SELECT count(*) FROM species_t), (SELECT count(DISTINCT id_no) FROM species_t),
            (SELECT count(*) FROM richness_t), (SELECT max(species) FROM richness_t),
            (SELECT count(*) FROM richness_t WHERE fish+shrimp+snail <> species),
            (SELECT count(DISTINCT h0) FROM richness_t)""").fetchall()[0], "= species rows, species, cells, max richness, bad rows, h0", flush=True)

    # --- the annotated list
    def status(s):
        g = s["gbif"]
        if g.get("matchType") in (None, "NONE"):
            return "not found"
        if g.get("matchType") == "HOMONYM":
            return "homonym only"
        if s["valid_as_written"]:
            return "accepted"
        if g.get("status") == "DOUBTFUL":
            return "doubtful"
        mis = (s["matched"] != s["name"]) or g.get("matchType") == "FUZZY"
        syn = g.get("status") == "SYNONYM"
        return {(True, True): "misspelling and synonym", (True, False): "misspelling",
                (False, True): "synonym", (False, False): "accepted"}[(mis, syn)]

    def evidence(s):
        g = s["gbif"]; out = []
        if s["name"] in NAMES:
            out.append(f"Matched as {s['matched']} on the list author's advice: {s['why']}.")
        elif s["matched"] != s["name"]:
            out.append(f"Spelling corrected by hand to {s['matched']}.")
        if s["valid_as_written"]:
            out.append(f"The list author confirms the name is {s['valid_as_written']}, so it is matched to IUCN only under this name.")
        if g.get("matchType") == "HOMONYM":
            return " ".join(out + [f"GBIF Backbone has this name only outside the list's taxon: {g.get('scientificName')} "
                                   f"(key {g.get('usageKey')}, {g.get('class')}, {g.get('family')}), so it is left unmatched."])
        if g.get("matchType") in (None, "NONE"):
            return " ".join(out + ["No GBIF Backbone match (strict)."])
        kind = {"EXACT": "exact", "FUZZY": f"fuzzy (confidence {g.get('confidence')})"}.get(g["matchType"], g["matchType"])
        if g.get("status") == "SYNONYM":
            out.append(f"GBIF Backbone: {kind} match to {g.get('scientificName')} (key {g.get('usageKey')}), which GBIF treats as a synonym of {g.get('species')} (key {g.get('speciesKey')}).")
        elif g.get("status") == "DOUBTFUL":
            out.append(f"GBIF Backbone: {kind} match to {g.get('scientificName')} (key {g.get('usageKey')}), status doubtful.")
        else:
            out.append(f"GBIF Backbone: {kind} match to {g.get('scientificName')} (key {g.get('usageKey')}), accepted.")
        how = s["iucn_how"]
        out.append({"name": "IUCN range under the name as matched.",
                    "accepted name": f"IUCN range under the GBIF accepted name {s['iucn_name']}.",
                    "iucn synonym": f"IUCN range under {s['iucn_name']}, which GBIF places under the same accepted name."}.get(
            how, "No IUCN range under the name, the GBIF accepted name or its synonyms."))
        return " ".join(out)

    for r in keep:
        s = sp[norm(r["Species"])]; g = s["gbif"]; iid = s["iucn_id"]; hom = g.get("matchType") == "HOMONYM"
        if r["Taxa"].strip() == "Snail" and r["Family"] == "Neritidae" and norm(r["Species"]).split(" ")[0] in ("Septaria", "Smaragdia"):
            r["Notes"] = (r["Notes"] + " " if r["Notes"].strip() else "") + "Family corrected from Teredinidae to Neritidae (2026-11-30)."
        r.update({
            "matched_name": g.get("species") or "", "name_status": status(s),
            "iucn_range": "yes" if iid in usable else (why.get(iid, "no") if iid else "no"),
            "iucn_name": s["iucn_name"] or "", "iucn_id": iid or "", "match_evidence": evidence(s),
            "gbif_record": GBIF + str(g["usageKey"]) if g.get("usageKey") and not hom else "",
            "gbif_accepted_record": GBIF + str(g["speciesKey"]) if g.get("speciesKey") and g.get("speciesKey") != g.get("usageKey") and not hom else "",
            "iucn_assessment": f"https://www.iucnredlist.org/species/{iid}/{assess[iid]}" if iid and assess.get(iid) else ""})
    with open(local / "species.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=orig_cols + ANNOT + ["JC comments"], extrasaction="ignore")
        w.writeheader(); w.writerows(keep)
    st = Counter((r["Taxa"].strip(), r["name_status"]) for r in keep)
    print("name_status:", dict(st), flush=True)
    print("iucn_range yes rows:", sum(r["iucn_range"] == "yes" for r in keep), "of", len(keep), flush=True)
    json.dump({"rows": len(keep), "names": len(sp), "iucn_species": len(ids), "counted_species": len(usable),
               "by_taxon": dict(Counter(ids[i][0] for i in usable))}, open(local / "summary.json", "w"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], cells="--no-cells" not in sys.argv)
