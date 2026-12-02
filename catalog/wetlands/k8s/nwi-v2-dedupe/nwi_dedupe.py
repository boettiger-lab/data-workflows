"""Drop NWI records duplicated across state files (#1111).

FWS state downloads overlap at state borders, and the nwi-v2 merge kept every copy: 2,302,743
groups, 2,359,949 extra records, measured 2026-12-02. A duplicate group is records from
different `state_code` with the same ATTRIBUTE, ACRES (3 dp) and centroid (4 dp, ~10 m); on
the CA-OR border 99.8% of such pairs have byte-identical geometry. Each group keeps one record:
the one whose `state_code` is the state containing its centroid (Census 2024 states), else the
lowest `_cng_fid`. `state_code` filters therefore still return a state's own wetlands.

  nwi_dedupe.py plan        -> nwi-dedupe/drop.parquet (_cng_fid, keep_fid)
  nwi_dedupe.py flat        -> nwi-dedupe/nwi-v2.parquet, the flat file without dropped records
  nwi_dedupe.py hex <index> -> nwi-dedupe/hex/h0=<cell>/data_0.parquet for the index-th live
                               partition, without dropped records

Reads and writes only under s3://public-wetlands; writes only the nwi-dedupe/ staging prefix.
"""
import os
import sys
import time

import duckdb

B = "s3://public-wetlands"
FLAT = f"{B}/nwi-v2.parquet"
HEX = f"{B}/nwi-v2/hex"
STAGE = f"{B}/nwi-dedupe"
DROP = f"{STAGE}/drop.parquet"
STATES = "s3://public-census/census-2024/state.parquet"


def connect():
    c = duckdb.connect()
    for ext in ("httpfs", "spatial"):
        c.execute(f"INSTALL {ext}; LOAD {ext};")
    c.execute("SET temp_directory='/tmp/duckdb'")
    c.execute(f"SET memory_limit='{os.environ.get('DUCKDB_MEMORY', '24GB')}'")
    c.execute(f"SET threads={int(os.environ.get('DUCKDB_THREADS', '8'))}")
    c.execute(
        "CREATE SECRET nrp (TYPE S3, KEY_ID ?, SECRET ?, ENDPOINT ?, URL_STYLE 'path', USE_SSL false, REGION 'us-west-2')",
        [os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"], os.environ["AWS_S3_ENDPOINT"]],
    )
    return c


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def plan(c):
    c.execute(f"""
    CREATE TABLE k AS
    SELECT _cng_fid, state_code, ATTRIBUTE, round(ACRES, 3) ac,
           round(ST_X(ST_Centroid(geometry)), 4) x, round(ST_Y(ST_Centroid(geometry)), 4) y
    FROM read_parquet('{FLAT}')""")
    say("keys", c.execute("SELECT count(*) FROM k").fetchone())
    c.execute("""
    CREATE TABLE g AS
    SELECT ATTRIBUTE, ac, x, y FROM k GROUP BY ALL HAVING count(DISTINCT state_code) > 1""")
    c.execute("CREATE TABLE m AS SELECT k.* FROM k JOIN g USING (ATTRIBUTE, ac, x, y)")
    say("groups", c.execute("SELECT count(*) FROM g").fetchone(), "members", c.execute("SELECT count(*) FROM m").fetchone())
    c.execute(f"CREATE TABLE st AS SELECT STUSPS, ST_GeomFromWKB(ST_AsWKB(geom)) geom FROM read_parquet('{STATES}')")
    c.execute("""
    CREATE TABLE gs AS
    SELECT g.ATTRIBUTE, g.ac, g.x, g.y, any_value(st.STUSPS) cstate
    FROM g LEFT JOIN st ON ST_Contains(st.geom, ST_Point(g.x, g.y))
    GROUP BY ALL""")
    c.execute("""
    CREATE TABLE keep AS
    SELECT ATTRIBUTE, ac, x, y,
           arg_min(_cng_fid, (CASE WHEN state_code = cstate THEN 0 ELSE 1 END, _cng_fid)) keep_fid
    FROM m JOIN gs USING (ATTRIBUTE, ac, x, y) GROUP BY ALL""")
    c.execute(f"""
    COPY (SELECT m._cng_fid, keep.keep_fid FROM m JOIN keep USING (ATTRIBUTE, ac, x, y)
          WHERE m._cng_fid <> keep.keep_fid ORDER BY 1)
    TO '{DROP}' (FORMAT parquet, COMPRESSION zstd)""")
    n, = c.execute(f"SELECT count(*) FROM read_parquet('{DROP}')").fetchone()
    nostate, = c.execute("SELECT count(*) FROM gs WHERE cstate IS NULL").fetchone()
    kept_in_state, = c.execute(
        "SELECT count(*) FROM keep JOIN gs USING (ATTRIBUTE, ac, x, y) JOIN k ON k._cng_fid = keep.keep_fid "
        "WHERE k.state_code = gs.cstate").fetchone()
    say(f"drop {n:,} records; groups whose centroid is in no state: {nostate:,}; "
        f"groups kept under the centroid's own state: {kept_in_state:,}")


def flat(c):
    c.execute(f"""
    COPY (SELECT f.* FROM read_parquet('{FLAT}') f ANTI JOIN read_parquet('{DROP}') d USING (_cng_fid))
    TO '{STAGE}/nwi-v2.parquet' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 2000)""")
    total, = c.execute(f"SELECT count(*) FROM read_parquet('{FLAT}')").fetchone()
    drop, = c.execute(f"SELECT count(*) FROM read_parquet('{DROP}')").fetchone()
    out, = c.execute(f"SELECT count(*) FROM read_parquet('{STAGE}/nwi-v2.parquet')").fetchone()
    say(f"flat: {total:,} - {drop:,} = {out:,}")
    assert out == total - drop, (total, drop, out)


def hex_part(c, i):
    files = sorted(r[0] for r in c.execute(f"SELECT file FROM glob('{HEX}/h0=*/data_0.parquet')").fetchall())
    assert len(files) == 10, files
    src = files[i]
    part = src.split("/hex/")[1]
    dst = f"{STAGE}/hex/{part}"
    c.execute(f"""
    COPY (SELECT h.* FROM read_parquet('{src}') h ANTI JOIN read_parquet('{DROP}') d USING (_cng_fid)
          ORDER BY h.h10)
    TO '{dst}' (FORMAT parquet, COMPRESSION zstd)""")
    a, = c.execute(f"SELECT count(*) FROM read_parquet('{src}')").fetchone()
    b, = c.execute(f"SELECT count(*) FROM read_parquet('{dst}')").fetchone()
    say(f"{part}: {a:,} -> {b:,} rows")


if __name__ == "__main__":
    os.makedirs("/tmp/duckdb", exist_ok=True)
    c = connect()
    mode = sys.argv[1]
    if mode == "plan":
        plan(c)
    elif mode == "flat":
        flat(c)
    elif mode == "hex":
        hex_part(c, int(sys.argv[2]))
    else:
        sys.exit(f"unknown mode {mode}")
    say("OK")
