#!/usr/bin/env python3
"""Exact-geometry reference for glen-benchmark bio-amazon-basin-carbon-protected (#192).

Share of the Amazon basin's vulnerable carbon (Noon et al. v2, 2024) inside the union of WDPA
polygons (June 2026, any status), from the ~300 m density COG: each pixel weighted by its ground
area (spherical, authalic radius) and by its exact coverage fraction (exactextract).

  python3 exact_basin.py BASIN_PARQUET TILE_DIR COG OUT_DIR   # one 2-degree latitude band per pod
Band i = JOB_COMPLETION_INDEX covers latitudes LAT0 + 2i .. LAT0 + 2i + 2 across the basin.
"""
import json, math, os, sys
from pathlib import Path

import numpy as np
import shapely
import pyarrow as pa, pyarrow.parquet as pq

HYBAS = 6030007000
SUB, MARGIN, R = 2.0, 0.2, 6371007.2


def main(basin_pq, tiles_dir, cog, out):
    import duckdb, geopandas as gpd, rasterio
    from exactextract import exact_extract
    from rasterio.io import MemoryFile
    from rasterio.windows import Window
    con = duckdb.connect(); con.execute("INSTALL spatial; LOAD spatial")
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{basin_pq}')").fetchall()]
    g = next(c for c in ("geometry", "geom", "SHAPE", "Shape") if c in cols)
    wkb = con.execute(f"SELECT ST_AsWKB({g}::GEOMETRY) FROM read_parquet('{basin_pq}') WHERE HYBAS_ID = {HYBAS}").fetchone()[0]
    basin = shapely.make_valid(shapely.from_wkb(bytes(wkb)))
    bx0, by0, bx1, by1 = basin.bounds
    lat0 = math.floor(by0 / SUB) * SUB
    i = int(os.environ.get("JOB_COMPLETION_INDEX", "0"))
    y0 = lat0 + i * SUB; y1 = y0 + SUB
    res = {"band": i, "lat": [y0, y1], "basin_mgc": 0.0, "wdpa_mgc": 0.0, "subtiles": 0}
    if y0 >= by1:
        print("past the basin"); write(out, res); return
    # WDPA parcels from the #1010 tiles that touch this band (all statuses: src 'w')
    tiles = {int(r * 36 + c) for c in range(int((bx0 + 180) // 10), int((bx1 + 180) // 10) + 1)
             for r in range(int((y0 - MARGIN + 90) // 10), int((y1 + MARGIN + 90) // 10) + 1)}
    parts = []
    for t in sorted(tiles):
        for f in Path(tiles_dir, f"tile={t}").glob("*.parquet"):
            tb = pq.read_table(f, columns=["src", "wkb"])
            m = np.array(tb.column("src").to_pylist()) == "w"
            parts += [w for w, k in zip(tb.column("wkb").to_pylist(), m) if k]
    W = shapely.from_wkb(parts) if parts else np.array([], dtype=object)
    tree = shapely.STRtree(W)
    print(f"band {i}: {len(W)} WDPA parcels from tiles {sorted(tiles)}", flush=True)
    with rasterio.open(cog) as src:
        T, prof = src.transform, src.profile
        x = math.floor(bx0 / SUB) * SUB
        while x < bx1:
            box = shapely.box(x, y0, x + SUB, y1)
            B = shapely.intersection(basin, box)
            if not B.is_empty:
                big = shapely.box(x - MARGIN, y0 - MARGIN, x + SUB + MARGIN, y1 + MARGIN)
                cand = W[tree.query(big, predicate="intersects")]
                if len(cand):
                    c2 = shapely.make_valid(shapely.clip_by_rect(cand, *big.bounds))
                    c2 = shapely.get_parts(c2); c2 = c2[np.isin(shapely.get_type_id(c2), [3, 6])]
                    U = shapely.intersection(shapely.union_all(c2), B) if len(c2) else shapely.Polygon()
                else:
                    U = shapely.Polygon()
                pad = 0.01
                c0 = math.floor((x - pad - T.c) / T.a); c1 = math.ceil((x + SUB + pad - T.c) / T.a)
                r0 = math.floor((y1 + pad - T.f) / T.e); r1 = math.ceil((y0 - pad - T.f) / T.e)
                win = Window(c0, r0, c1 - c0, r1 - r0)
                a = src.read(1, window=win, boundless=True, fill_value=0).astype("float64")
                nd = src.nodata
                if nd is not None:
                    a[a == nd] = 0
                a[~np.isfinite(a) | (a < 0)] = 0
                tr = src.window_transform(win)
                # ground area of each pixel row, in hectares (spherical, authalic radius)
                lat_top = tr.f + np.arange(a.shape[0]) * tr.e
                lat_bot = lat_top + tr.e
                ha = (R ** 2 * math.radians(abs(tr.a)) *
                      np.abs(np.sin(np.radians(lat_top)) - np.sin(np.radians(lat_bot)))) / 1e4
                mgc = a * ha[:, None]          # Mg C per pixel
                p = dict(prof); p.update(driver="GTiff", height=a.shape[0], width=a.shape[1], transform=tr,
                                         dtype="float64", nodata=None, tiled=False, compress=None,
                                         blockxsize=None, blockysize=None, count=1)
                with MemoryFile() as mf:
                    with mf.open(**{k: v for k, v in p.items() if v is not None}) as dst:
                        dst.write(mgc, 1)
                    with mf.open() as ds:
                        geoms = [("basin", B)] + ([("wdpa", U)] if not U.is_empty else [])
                        gdf = gpd.GeoDataFrame({"k": [k for k, _ in geoms]}, geometry=[g for _, g in geoms], crs="EPSG:4326")
                        st = exact_extract(ds, gdf, ["sum"], include_cols=["k"], output="pandas")
                        for _, r in st.iterrows():
                            res[f"{r.k}_mgc"] += float(r["sum"])
                res["subtiles"] += 1
                print(f"  sub ({x},{y0}) basin {res['basin_mgc']/1e9:.3f} Gt wdpa {res['wdpa_mgc']/1e9:.3f} Gt", flush=True)
            x += SUB
    write(out, res)


def write(out, res):
    Path(out).mkdir(parents=True, exist_ok=True)
    Path(out, f"band-{res['band']}.json").write_text(json.dumps(res))
    print(json.dumps(res), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:5])
