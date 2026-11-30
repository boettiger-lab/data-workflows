"""Assemble the Ramsar source GeoParquet from the RSIS download (#1074).

  build_source.py <rsis_dir> <out.parquet>

Geometry, per site (scope decision on #1074, 2026-11-28):
1. 'RSIS boundary'      every RSIS boundary feature (ramsar_sdi:features_published);
2. 'WDPA Ramsar record' for a site with no RSIS boundary, the polygon(s) of the WDPA record
                        designated 'Wetland of International Importance (Ramsar Site)' that matches
                        it. The WDPA record's ISO3 must include the site's country, and then one
                        of two rules: within MAX_DEG of the site's point with the names agreeing
                        (Jaro-Winkler >= NAME_MIN) or the WDPA reported area within 0.8-1.25 times
                        the official area; or, for multi-unit complexes whose point
                        lies away from every unit, within FAR_DEG with identical names after
                        normalising case, accents and punctuation. Each WDPA record is used for one site at most.
                        wdpa_site_id and wdpa_match record the record and the evidence;
3. 'RSIS centroid'      otherwise, the site's RSIS point.
The 35 Russian sites RSIS no longer publishes are located by the RSIS site-table coordinates
(source 'RSIS site table point' if no WDPA record matches).
Attributes come from the RSIS site export (s3://public-wetlands/ramsar/site-details.parquet),
joined on ramsarid; a site missing from it keeps the WFS name, country and official area.
"""
import os, sys
import duckdb

rsis, out = sys.argv[1], sys.argv[2]
MAX_DEG, NAME_MIN = 0.05, 0.85      # near rule: within ~5 km, name or area agrees
FAR_DEG = 1.0                       # complex rule: within ~100 km, identical names
RUSSIA = [110, 111, 112] + list(range(668, 700))
con = duckdb.connect()
con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs")
con.execute("SET memory_limit='24GiB'; SET temp_directory='/tmp/spill'")
con.execute("CREATE SECRET s3 (TYPE S3, KEY_ID '{}', SECRET '{}', ENDPOINT '{}', URL_STYLE 'path', USE_SSL false)".format(
    os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"], os.environ["AWS_S3_ENDPOINT"]))
con.execute(f"CREATE TABLE poly AS SELECT CAST(ramsarid AS BIGINT) AS rid, * FROM ST_Read('{rsis}/features_published.geojson')")
con.execute(f"CREATE TABLE cent AS SELECT CAST(ramsarid AS BIGINT) AS rid, * FROM ST_Read('{rsis}/features_centroid_published.geojson')")
con.execute("CREATE TABLE sd0 AS SELECT * FROM read_parquet('s3://public-wetlands/ramsar/site-details.parquet')")
con.execute("CREATE TABLE sd AS SELECT * EXCLUDE (Latitude, Longitude) FROM sd0")

# sites needing geometry, with the point that locates them
con.execute(f"""
  CREATE TABLE need AS
  SELECT rid, officialname AS wname_rsis, TRY_CAST(area_off AS DOUBLE) AS ha_rsis, iso3, geom AS pt, 'RSIS centroid' AS ptsrc
  FROM cent WHERE rid NOT IN (SELECT rid FROM poly)
  UNION ALL
  SELECT ramsarid, "Site name", "Area (ha)", 'RUS', ST_Point(Longitude, Latitude), 'RSIS site table point'
  FROM sd0 WHERE ramsarid IN ({','.join(map(str, RUSSIA))})
    AND ramsarid NOT IN (SELECT rid FROM cent) AND ramsarid NOT IN (SELECT rid FROM poly)""")
con.execute("""
  CREATE TABLE need2 AS SELECT n.*, coalesce(sd."Site name", n.wname_rsis) AS name, coalesce(sd."Area (ha)", n.ha_rsis) AS ha
  FROM need n LEFT JOIN sd ON sd.ramsarid = n.rid""")

# WDPA Ramsar records, one row per parcel and one geometry per site
con.execute("""
  CREATE TABLE wp AS SELECT SITE_ID, SITE_PID, NAME_ENG, ISO3, REP_AREA, ST_GeomFromWKB(ST_AsWKB(SHAPE)) AS g
  FROM read_parquet('s3://public-wdpa/wdpa.parquet')
  WHERE DESIG_ENG = 'Wetland of International Importance (Ramsar Site)'""")
con.execute("CREATE TABLE ws AS SELECT SITE_ID, any_value(NAME_ENG) wname, any_value(ISO3) iso3, SUM(REP_AREA) rep_km2, ST_Union_Agg(ST_MakeValid(g)) g FROM wp GROUP BY SITE_ID")
print("WDPA Ramsar records:", con.execute("SELECT COUNT(*), (SELECT COUNT(*) FROM wp) FROM ws").fetchone())

con.execute(f"""
  CREATE TABLE cand AS
  SELECT n.rid, w.SITE_ID, ST_Distance(n.pt, w.g) AS dist_deg,
         jaro_winkler_similarity(lower(n.name), lower(w.wname)) AS name_sim,
         regexp_replace(lower(strip_accents(n.name)), '[^a-z0-9]', '', 'g') = regexp_replace(lower(strip_accents(w.wname)), '[^a-z0-9]', '', 'g') AS same_name,
         (w.rep_km2 * 100) / NULLIF(n.ha, 0) AS area_ratio
  FROM need2 n JOIN ws w ON ST_DWithin(n.pt, w.g, {FAR_DEG}) AND contains(w.iso3, n.iso3)""")
con.execute(f"""
  CREATE TABLE ok AS SELECT * FROM cand
  WHERE (dist_deg <= {MAX_DEG} AND (name_sim >= {NAME_MIN} OR area_ratio BETWEEN 0.8 AND 1.25))
     OR (dist_deg <= {FAR_DEG} AND same_name)""")
# best record per site, then each record to one site only
con.execute("""
  CREATE TABLE m AS SELECT * FROM (
    SELECT * FROM ok QUALIFY row_number() OVER (PARTITION BY rid ORDER BY name_sim DESC, abs(ln(coalesce(area_ratio, 1e9))), dist_deg) = 1)
  QUALIFY row_number() OVER (PARTITION BY SITE_ID ORDER BY name_sim DESC, abs(ln(coalesce(area_ratio, 1e9))), dist_deg) = 1""")
print("sites needing geometry:", con.execute("SELECT ptsrc, COUNT(*) FROM need2 GROUP BY 1").fetchall())
print("with any WDPA candidate nearby:", con.execute("SELECT COUNT(DISTINCT rid) FROM cand").fetchone()[0])
print("matched:", con.execute("SELECT COUNT(*) FROM m").fetchone()[0],
      "| rejected (candidates, no agreement):", con.execute("SELECT COUNT(DISTINCT rid) FROM cand WHERE rid NOT IN (SELECT rid FROM m)").fetchone()[0])
print("match evidence, quartiles of name_sim / area_ratio / km:", con.execute(
    "SELECT quantile_cont(name_sim,[0.25,0.5,0.75]), quantile_cont(area_ratio,[0.25,0.5,0.75]), quantile_cont(dist_deg*111,[0.5,0.9,1.0]) FROM m").fetchone())

sd_types = {r[0]: r[1] for r in con.execute("DESCRIBE sd").fetchall()}
sd_cols = [c for c in sd_types if c != "ramsarid"]
fill = {"Site name": "wname", "Country": "country", "Area (ha)": "area"}
sel = ", ".join(
    f'COALESCE(sd."{c}", TRY_CAST(g.{fill[c]} AS {sd_types[c]})) AS "{c}"' if c in fill else f'sd."{c}"'
    for c in sd_cols)
con.execute(f"""
  CREATE TABLE src AS
  SELECT g.rid AS ramsarid, {sel}, g.source, g.wdpa_site_id, g.wdpa_match, g.geom FROM (
    SELECT rid, officialname AS wname, country_en AS country, area_off AS area, 'RSIS boundary' AS source,
           NULL::BIGINT AS wdpa_site_id, NULL::VARCHAR AS wdpa_match, geom FROM poly
    UNION ALL
    SELECT m.rid, NULL, NULL, NULL, 'WDPA Ramsar record', m.SITE_ID,
           printf('distance %.1f km; name similarity %.2f; area ratio %s', m.dist_deg * 111, m.name_sim,
                  coalesce(printf('%.2f', m.area_ratio), 'n/a')),
           ST_MakeValid(wp.g)
    FROM m JOIN wp ON wp.SITE_ID = m.SITE_ID
    UNION ALL
    SELECT rid, wname_rsis, NULL, ha_rsis, ptsrc, NULL, NULL, pt FROM need2 WHERE rid NOT IN (SELECT rid FROM m)
  ) g LEFT JOIN sd ON sd.ramsarid = g.rid
  ORDER BY ramsarid""")
print("rows / sites by source:", con.execute(
    "SELECT source, COUNT(*), COUNT(DISTINCT ramsarid) FROM src GROUP BY 1 ORDER BY 1").fetchall())
print("US sites by source:", con.execute(
    "SELECT source, COUNT(DISTINCT ramsarid) FROM src WHERE Country = 'United States of America' GROUP BY 1 ORDER BY 1").fetchall())
print("US sites still points:", con.execute(
    "SELECT string_agg(DISTINCT \"Site name\", '; ') FROM src WHERE Country = 'United States of America' AND source NOT IN ('RSIS boundary','WDPA Ramsar record')").fetchone()[0])
print("site-details sites not in output:", con.execute(
    "SELECT string_agg(CAST(ramsarid AS VARCHAR)||' '||\"Site name\", '; ') FROM sd WHERE ramsarid NOT IN (SELECT ramsarid FROM src)").fetchone()[0])
print("invalid geometries:", con.execute("SELECT COUNT(*) FROM src WHERE NOT ST_IsValid(geom)").fetchone()[0])
con.execute(f"COPY src TO '{out}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 2000)")
con.execute(f"COPY (SELECT n.rid, n.name, n.ha, c.SITE_ID, w.wname, c.dist_deg*111 AS km, c.name_sim, c.area_ratio, c.rid IN (SELECT rid FROM m) AS used "
            f"FROM cand c JOIN need2 n USING (rid) JOIN ws w USING (SITE_ID) ORDER BY n.rid) TO '{out}.matches.csv' (HEADER)")
print("wrote", out)
