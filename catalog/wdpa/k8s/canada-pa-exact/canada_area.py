#!/usr/bin/env python3
"""Exact-geometry reference for glen-benchmark orig-canada-pa-area (#192).

Area inside at least one WDPA (June 2026) polygon whose ISO3 includes CAN, any status, land and
sea, after make_valid, dissolved. The union is cut into 2-degree boxes, so overlaps are removed
exactly and the pieces add up. Each piece is measured three ways:
  A: WGS84 ellipsoid area, edges straight in longitude/latitude (densified to 0.01 deg): the
     convention of H3 and the hex cover_frac methods
  B: WGS84 ellipsoid area, edges as geodesics (pyproj Geod): the question as asked
  C: Mollweide (ESRI:54009) area of the vertices as given. PROJ's Mollweide is on a sphere, so it
     is not equal-area on the ellipsoid: about 0.4% low at 60N
  D: Mollweide area after densifying, to separate the sphere effect from the edge effect
Box edges are shared by neighbouring pieces and cancel in each sum.

  python3 canada_area.py WDPA_PARQUET OUT_JSON
"""
import json, math, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import shapely

SUB = 2.0
G = None


def init(wkbs):
    global G, T
    G = shapely.make_valid(shapely.from_wkb(wkbs))
    T = shapely.STRtree(G)


def piece(box_xy):
    from pyproj import Geod, Transformer
    x, y = box_xy
    box = shapely.box(x, y, x + SUB, y + SUB)
    idx = T.query(box, predicate="intersects")
    if len(idx) == 0:
        return (0.0, 0.0, 0.0, 0.0, 0)
    parts = shapely.clip_by_rect(G[idx], x, y, x + SUB, y + SUB)
    parts = shapely.get_parts(shapely.make_valid(parts[~shapely.is_empty(parts)]))
    parts = parts[np.isin(shapely.get_type_id(parts), [3, 6])]
    if len(parts) == 0:
        return (0.0, 0.0, 0.0, 0.0, 0)
    U = shapely.intersection(shapely.union_all(parts), box)
    polys = shapely.get_parts(U)
    polys = polys[shapely.get_type_id(polys) == 3]
    fwd = Transformer.from_crs("EPSG:4326", "ESRI:54009", always_xy=True)
    tm = lambda g: shapely.transform(g, lambda c: np.column_stack(fwd.transform(c[:, 0], c[:, 1])))
    geod = Geod(ellps="WGS84")
    dense = shapely.segmentize(polys, 0.01)
    a = sum(abs(geod.geometry_area_perimeter(p)[0]) for p in dense)      # ellipsoid, lon/lat-straight edges
    b = sum(abs(geod.geometry_area_perimeter(p)[0]) for p in polys)      # ellipsoid, geodesic edges
    c = float(shapely.area(tm(polys)).sum())                             # Mollweide (sphere), as given
    d = float(shapely.area(tm(dense)).sum())                             # Mollweide (sphere), densified
    return (a, b, c, d, len(idx))


def main(src, out):
    import duckdb, os
    con = duckdb.connect(); con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs")
    if src.startswith("s3://"):
        con.execute(f"""CREATE SECRET (TYPE S3, KEY_ID '{os.environ.get("AWS_ACCESS_KEY_ID","")}', SECRET '{os.environ.get("AWS_SECRET_ACCESS_KEY","")}',
                        ENDPOINT 'rook-ceph-rgw-nautiluss3.rook', URL_STYLE 'path', USE_SSL false)""")
    rows = con.execute(f"""SELECT ST_AsWKB(SHAPE::GEOMETRY), ISO3 LIKE '%CAN%' AS lk FROM read_parquet('{src}')
                           WHERE list_contains(string_split(ISO3, ';'), 'CAN')""").fetchall()
    wkbs = [bytes(r[0]) for r in rows]
    print(f"{len(wkbs)} parcels (LIKE '%CAN%' matches {sum(r[1] for r in rows)})", flush=True)
    g = shapely.from_wkb(wkbs)
    x0, y0, x1, y1 = shapely.total_bounds(g)
    boxes = [(x, y) for x in np.arange(math.floor(x0 / SUB) * SUB, x1, SUB)
             for y in np.arange(math.floor(y0 / SUB) * SUB, y1, SUB)]
    print(f"{len(boxes)} boxes over {x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}", flush=True)
    import multiprocessing
    with ProcessPoolExecutor(int(os.environ.get("NPROC", "8")), mp_context=multiprocessing.get_context("fork"),
                             initializer=init, initargs=(wkbs,)) as ex:
        res = list(ex.map(piece, boxes, chunksize=4))
    A, B, C, D = (sum(r[i] for r in res) / 1e6 for i in range(4))
    out_d = {"parcels": len(wkbs), "boxes": len(boxes), "km2_ellipsoid_lonlat_edges": A,
             "km2_ellipsoid_geodesic_edges": B, "km2_mollweide_as_given": C, "km2_mollweide_densified": D}
    print(json.dumps(out_d), flush=True)
    open(out, "w").write(json.dumps(out_d))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
