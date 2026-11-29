#!/usr/bin/env python3
"""Re-geocode LandVote (#747): every row's geometry must lie in its own state.

The published geometry matched place names without the state (Claremont CA -> Claremont NH).
The geocoding code is lost and the geocoded source is gone, so this rebuilds geometry from the
published attributes, which are correct, against Census TIGER 2024:

  State rows                 unchanged (state geometry)
  County rows                unchanged (county geometry; all correct, 2026-11-20 check)
  Municipal rows             re-matched by name within the row's state: places first, then
                             active county subdivisions (townships, New England towns). A
                             candidate must intersect the row's county; Connecticut, whose 2024
                             TIGER has planning regions instead of counties, matches on a
                             name unique in the state. Otherwise county fallback.
  Special District rows      one row per member place, but the place is not recorded (municipal
                             holds the district name). A row whose geometry intersects its own
                             county keeps it; the rest get the county geometry.
  no county available (CT)   state geometry

`geometry_source` records which: state, county, place, county_subdivision, kept,
county_fallback or state_fallback. The job fails if any non-statewide row's point on surface is
outside its own state.

  python3 geocode_747.py LANDVOTE PLACE COUNTY STATE COUSUB_DIR OUT_DIR
"""
import sys

import duckdb

FIPS = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT",
        "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL",
        "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD",
        "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE",
        "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
        "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
        "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV",
        "55": "WI", "56": "WY", "60": "AS", "66": "GU", "69": "MP", "72": "PR", "78": "VI"}

NORM = "regexp_replace(lower(trim({x})), '[^a-z0-9 ]', '', 'g')"
STRIP = ("regexp_replace(regexp_replace(" + NORM + ", '^(charter township|city|town|village|borough|township) of ', ''),"
         " ' (charter township|township|borough|village|town|city|municipality|plantation|cdp)$', '')")


def n(x):
    return NORM.format(x=x)


def s(x):
    return STRIP.format(x=x)


def main(landvote, place, county, state, cousub_dir, out):
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
    con.execute("CREATE TABLE fips AS SELECT * FROM (VALUES " +
                ",".join(f"('{k}','{v}')" for k, v in FIPS.items()) + ") f(fp, st)")
    con.execute(f"CREATE TABLE lv AS SELECT * REPLACE (ST_GeomFromWKB(ST_AsWKB(geom)) AS geom) FROM read_parquet('{landvote}')")
    con.execute(f"""CREATE TABLE st AS SELECT f.st, ST_GeomFromWKB(ST_AsWKB(s.geom)) AS geom FROM read_parquet('{state}') s
                    JOIN fips f ON f.fp = s.STATEFP""")
    con.execute(f"""CREATE TABLE co AS SELECT f.st, c.NAMELSAD, {n('c.NAMELSAD')} AS k, ST_GeomFromWKB(ST_AsWKB(c.geom)) AS geom
                    FROM read_parquet('{county}') c JOIN fips f ON f.fp = c.STATEFP""")
    con.execute(f"""
      CREATE TABLE cand AS
      SELECT f.st, 'place' AS kind, p.GEOID AS geoid, p.NAME AS name, p.NAMELSAD AS namelsad,
             p.FUNCSTAT AS funcstat, ST_GeomFromWKB(ST_AsWKB(p.geom)) AS geom
      FROM read_parquet('{place}') p JOIN fips f ON f.fp = p.STATEFP
""")
    import glob
    zips = sorted(glob.glob(f"{cousub_dir}/*.zip"))
    assert zips, "no county subdivision zips"
    for z in zips:
        con.execute(f"""
          INSERT INTO cand
          SELECT f.st, 'county_subdivision', c.GEOID, c.NAME, c.NAMELSAD, c.FUNCSTAT,
                 ST_GeomFromWKB(ST_AsWKB(c.geom))
          FROM ST_Read('/vsizip/{z}') c JOIN fips f ON f.fp = c.STATEFP
          WHERE c.FUNCSTAT NOT IN ('S', 'F', 'N')   -- drop statistical, fictitious, non-functioning""")
    print(con.execute("SELECT kind, count(*) FROM cand GROUP BY 1").fetchall(), flush=True)

    # Each non-state row's own county geometry (NULL where the name has no 2024 county: CT).
    con.execute(f"""
      CREATE TABLE rc AS
      SELECT lv._cng_fid, ANY_VALUE(co.geom) AS cgeom
      FROM lv LEFT JOIN co ON co.st = lv.state AND co.k = {n('lv.county')}
      WHERE lv.jurisdiction <> 'State' GROUP BY 1""")

    # Municipal candidates, scored. A candidate in the row's county wins; then an exact Census
    # name (NAMELSAD), a functioning government over a CDP, a place over a subdivision, and the
    # larger overlap with the county.
    con.execute(f"""
      CREATE TABLE mc AS
      SELECT lv._cng_fid, c.kind, c.geoid, c.namelsad, c.geom,
             rc.cgeom IS NOT NULL AND ST_Intersects(c.geom, rc.cgeom) AS in_county,
             rc.cgeom IS NULL AS no_county,
             ({n('c.namelsad')} = {n('lv.municipal')}) AS exact,
             (c.funcstat <> 'S') AS gov,
             CASE WHEN rc.cgeom IS NOT NULL AND ST_Intersects(c.geom, rc.cgeom)
                  THEN ST_Area(ST_Intersection(c.geom, rc.cgeom)) ELSE 0 END AS overlap
      FROM lv JOIN rc USING (_cng_fid)
      JOIN cand c ON c.st = lv.state
        AND ({n('c.namelsad')} = {n('lv.municipal')} OR {n('c.name')} = {n('lv.municipal')}
             OR {n('c.name')} = {s('lv.municipal')}
             -- Census names some places "<name> Town" / "<name> City" (Weymouth Town MA, Boise City ID)
             OR {n('c.name')} = {s('lv.municipal')} || ' town'
             OR {n('c.name')} = {s('lv.municipal')} || ' city')
      WHERE lv.jurisdiction = 'Municipal'""")
    con.execute("""
      CREATE TABLE mbest AS
      SELECT *, COUNT(*) OVER (PARTITION BY _cng_fid) AS n_cand,
             COUNT(DISTINCT geoid) FILTER (WHERE exact) OVER (PARTITION BY _cng_fid) AS n_exact
      FROM mc
      QUALIFY ROW_NUMBER() OVER (PARTITION BY _cng_fid
              ORDER BY in_county DESC, exact DESC, gov DESC, kind = 'place' DESC, overlap DESC, geoid) = 1""")
    # Accept: in the row's county; or, with no county to check (CT), every candidate is the same
    # location as the best (a CT town is both a place and a county subdivision).
    con.execute("""
      CREATE TABLE coloc AS
      SELECT b._cng_fid, BOOL_AND(ST_Intersects(m.geom, b.geom)) AS colocated
      FROM mbest b JOIN mc m USING (_cng_fid) GROUP BY 1""")
    con.execute("""
      CREATE TABLE macc AS SELECT b.* FROM mbest b JOIN coloc USING (_cng_fid)
      WHERE b.in_county OR (b.no_county AND coloc.colocated)""")

    con.execute("""
      CREATE TABLE out AS
      SELECT lv.* EXCLUDE (geom),
        CASE
          WHEN lv.jurisdiction = 'State' THEN lv.geom
          WHEN lv.jurisdiction = 'County' THEN lv.geom
          WHEN lv.jurisdiction = 'Municipal' AND m._cng_fid IS NOT NULL THEN m.geom
          WHEN lv.jurisdiction = 'Special District' AND rc.cgeom IS NOT NULL
               AND ST_Intersects(lv.geom, rc.cgeom) THEN lv.geom
          WHEN rc.cgeom IS NOT NULL THEN rc.cgeom
          ELSE st.geom END AS geom,
        CASE
          WHEN lv.jurisdiction = 'State' THEN 'state'
          WHEN lv.jurisdiction = 'County' THEN 'county'
          WHEN lv.jurisdiction = 'Municipal' AND m._cng_fid IS NOT NULL THEN m.kind
          WHEN lv.jurisdiction = 'Special District' AND rc.cgeom IS NOT NULL
               AND ST_Intersects(lv.geom, rc.cgeom) THEN 'kept'
          WHEN rc.cgeom IS NOT NULL THEN 'county_fallback'
          ELSE 'state_fallback' END AS geometry_source,
        m.geoid AS census_geoid,
        ST_Equals(lv.geom, CASE
          WHEN lv.jurisdiction IN ('State', 'County') THEN lv.geom
          WHEN lv.jurisdiction = 'Municipal' AND m._cng_fid IS NOT NULL THEN m.geom
          WHEN lv.jurisdiction = 'Special District' AND rc.cgeom IS NOT NULL
               AND ST_Intersects(lv.geom, rc.cgeom) THEN lv.geom
          WHEN rc.cgeom IS NOT NULL THEN rc.cgeom ELSE st.geom END) AS geom_unchanged
      FROM lv
      LEFT JOIN rc USING (_cng_fid)
      LEFT JOIN macc m USING (_cng_fid)
      LEFT JOIN st ON st.st = lv.state""")

    print(con.execute("""SELECT jurisdiction, geometry_source, count(*) rows,
                         count(DISTINCT landvote_id) measures, count(*) FILTER (WHERE geom_unchanged) unchanged
                         FROM out GROUP BY ALL ORDER BY ALL""").fetchdf().to_string(), flush=True)

    # Build check: every non-statewide row inside its own state.
    bad = con.execute("""
      SELECT o._cng_fid, o.landvote_id, o.state, o.county, o.municipal, o.jurisdiction, o.geometry_source
      FROM out o JOIN st ON st.st = o.state
      WHERE o.jurisdiction <> 'State' AND NOT ST_Contains(st.geom, ST_PointOnSurface(o.geom))""").fetchdf()
    nostate = con.execute("SELECT count(*) FROM out o WHERE NOT EXISTS (SELECT 1 FROM st WHERE st.st = o.state)").fetchone()[0]
    print(f"OFF-STATE ROWS: {len(bad)}; rows whose state has no 2024 polygon: {nostate}", flush=True)
    if len(bad):
        print(bad.head(40).to_string(), flush=True)

    # Rows that became identical (e.g. a district's wrong-place rows all falling back to the same
    # county) are dropped, as the old landvote-dedup step did. _cng_fid is left out: the
    # cng-datasets convert assigns fresh ids, and flat, hex and PMTiles are rebuilt together.
    cols = [r[0] for r in con.execute("DESCRIBE out").fetchall()
            if r[0] not in ("_cng_fid", "geom_unchanged", "geom")]
    keys = ", ".join(cols + ["ST_AsWKB(geom)"])
    con.execute(f"""CREATE TABLE final AS SELECT {", ".join(cols)}, geom FROM out
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY {keys} ORDER BY _cng_fid) = 1""")
    n0, n1, m0, m1 = con.execute("""SELECT (SELECT count(*) FROM out), (SELECT count(*) FROM final),
        (SELECT count(DISTINCT landvote_id) FROM out), (SELECT count(DISTINCT landvote_id) FROM final)""").fetchone()
    print(f"dedup: {n0} -> {n1} rows; measures {m0} -> {m1}", flush=True)
    assert m0 == m1, "dedup lost a measure"
    con.execute(f"""COPY (SELECT * FROM final ORDER BY landvote_id, state, county)
                    TO '{out}/landvote.parquet' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 2000)""")
    con.execute(f"""COPY (SELECT _cng_fid, landvote_id, state, county, municipal, jurisdiction,
                         geometry_source, census_geoid, geom_unchanged
                         FROM out ORDER BY state, landvote_id) TO '{out}/geocode-report.csv' (HEADER)""")
    if len(bad) or nostate:
        sys.exit("build check failed: rows outside their own state")
    print("OK: every non-statewide row lies in its own state", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:7])
