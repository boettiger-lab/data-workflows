#!/usr/bin/env python3
"""People inside protected areas per country, from GHS-POP 2020 at its native 3 arc-second
pixels (#1010). Builds on ../edge-tests-1010/edge_tests.py (tiling, clipping, exactextract).

Variants, each summed per country (ISO2 of the Overture land polygon holding the pixel centre;
'' where the centre is in no country, e.g. a coastal pixel centred offshore):

  total            : all people (denominator for shares)
  exact_wdpa       : exactextract coverage over the dissolved WDPA union (all statuses)
  exact_oecm       : same, WD-OECM
  exact_union      : WDPA ∪ WD-OECM
  exact_union_pp   : WDPA ∪ WD-OECM with Protected Planet's filters on WDPA
                     (STATUS <> 'Proposed', DESIG_ENG <> 'UNESCO-MAB Biosphere Reserve')
  paper_union      : Fajardo et al. 2026's rule on WDPA ∪ WD-OECM: 5 km x 5 km (25 km²)
                     Mollweide cells count as protected when >= 50% covered; people in those
                     cells are counted in full
  paper_union_pp   : the same rule on the Protected Planet-filtered union

Every union is dissolved, so nobody is counted twice. Geometry is clipped to each 2-degree
subtile, so subtiles add up exactly. Point-only WDPA sites are not in our data (polygon file).

  python3 pop_by_country.py prep  WDPA OECM COUNTRIES OUT   # split everything into tile=K/
  python3 pop_by_country.py run   TILE_DIR RASTER OUT       # one pod = one row of one tile
  python3 pop_by_country.py reduce RESULTS_DIR COUNTRIES TILE_LIST OUT_PARQUET
Tiles: col = floor((lon+180)/10) in 0..35, row = floor((lat+90)/10) in 0..17, tile = row*36+col.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

MARGIN = 0.2
SUB = float(os.environ.get("SUB_DEG", "2"))
PAPER_CELL_M = 5000.0          # 25 km² Mollweide cells
PAPER_THRESHOLD = 0.5
MOLL = "ESRI:54009"
VARIANTS = ("exact_wdpa", "exact_oecm", "exact_union", "exact_union_pp",
            "paper_union", "paper_union_pp")


# ----------------------------------------------------------------------------- prep
def _geom_col(con, src: str) -> str:
    cols = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{src}')").fetchall()}
    for c in ("SHAPE", "geom", "geometry"):
        if c in cols:
            return f"{c}::GEOMETRY" if cols[c].startswith("GEOMETRY") else f"ST_GeomFromWKB({c})"
    raise SystemExit(f"no geometry column in {src}: {sorted(cols)}")


def prep(wdpa: str, oecm: str, countries: str, out: str) -> None:
    import duckdb
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute(f"SET temp_directory='{out}/.tmp'")
    gw, go, gc = _geom_col(con, wdpa), _geom_col(con, oecm), _geom_col(con, countries)
    con.execute(f"""
      CREATE TABLE p AS SELECT row_number() OVER () AS id, * FROM (
      SELECT 'w' AS src, (STATUS IS DISTINCT FROM 'Proposed'
                          AND DESIG_ENG IS DISTINCT FROM 'UNESCO-MAB Biosphere Reserve') AS pp,
             NULL::VARCHAR AS cc, {gw} AS g FROM read_parquet('{wdpa}')
      UNION ALL
      SELECT 'o', TRUE, NULL, {go} FROM read_parquet('{oecm}')
      UNION ALL
      SELECT 'c', TRUE, country, {gc} FROM read_parquet('{countries}'))""")
    print(con.execute("SELECT src, pp, count(*) FROM p GROUP BY ALL ORDER BY ALL").fetchall(), flush=True)
    con.execute(f"""
      CREATE TABLE t AS
      SELECT p.id, r.row * 36 + c.col AS tile
      FROM (SELECT id, ST_XMin(g) x0, ST_XMax(g) x1, ST_YMin(g) y0, ST_YMax(g) y1 FROM p) p,
           range(greatest(0, floor((p.x0 - {MARGIN} + 180) / 10))::INT,
                 least(35, floor((p.x1 + {MARGIN} + 180) / 10))::INT + 1) c(col),
           range(greatest(0, floor((p.y0 - {MARGIN} + 90) / 10))::INT,
                 least(17, floor((p.y1 + {MARGIN} + 90) / 10))::INT + 1) r(row)""")
    con.execute(f"""
      COPY (SELECT t.tile, p.src, p.pp, p.cc, ST_AsWKB(p.g) AS wkb FROM t JOIN p USING (id))
      TO '{out}/tiles' (FORMAT parquet, PARTITION_BY (tile), COMPRESSION zstd)""")
    # Every tile holding land or a protected area gets a pod, so per-country totals are
    # complete; open-ocean tiles hold no people.
    tiles = [r[0] for r in con.execute("SELECT DISTINCT tile FROM t ORDER BY 1").fetchall()]
    Path(out, "tiles.txt").write_text("\n".join(map(str, tiles)) + "\n")
    print(f"{len(tiles)} tiles with land or protected areas", flush=True)


# ----------------------------------------------------------------------------- run
def tile_box(tile: int):
    row, col = divmod(tile, 36)
    return col * 10 - 180, row * 10 - 90, col * 10 - 170, row * 10 - 80


def run(tiles_dir: str, raster: str, out_dir: str) -> None:
    idx = int(os.environ.get("JOB_COMPLETION_INDEX", "0"))
    rows = int(round(10 / SUB))
    if os.environ.get("TILES"):
        units = [(int(t), r) for t in os.environ["TILES"].split(",") if t for r in range(rows)]
    else:
        tiles = [int(t) for t in Path(os.environ["TILE_LIST"]).read_text().split()]
        if idx // rows >= len(tiles):
            print(f"index {idx}: past the end of the tile list", flush=True)
            return
        units = [(tiles[idx // rows], idx % rows)]
    for tile, row in units:
        f = Path(tiles_dir) / f"tile={tile}"
        res = {"tile": tile, "row": row, "subtiles": 0, "people": {}}
        t0 = time.time()
        if f.exists():
            res = one_tile(tile, sorted(f.glob("*.parquet")), raster, row)
        res["seconds"] = round(time.time() - t0, 1)
        import resource
        res["maxrss_gb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / f"tile-{tile}-row-{row}.json").write_text(json.dumps(res))
        print(json.dumps({k: v for k, v in res.items() if k != "people"}), flush=True)


def one_tile(tile: int, files, raster: str, row: int) -> dict:
    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    import shapely

    tb = pa.concat_tables([pq.read_table(fp, columns=["src", "pp", "cc", "wkb"]) for fp in files])
    src = np.array(tb.column("src").to_pylist())
    pp = np.array(tb.column("pp").to_pylist(), dtype=bool)
    cc = np.array([c or "" for c in tb.column("cc").to_pylist()])
    g = shapely.from_wkb(tb.column("wkb").to_pylist())
    del tb
    layers = {"w": g[src == "w"], "wpp": g[(src == "w") & pp], "o": g[src == "o"]}
    trees = {k: shapely.STRtree(v) for k, v in layers.items()}
    countries = (g[src == "c"], cc[src == "c"])
    x0, y0, x1, y1 = tile_box(tile)
    out = {"tile": tile, "row": row, "subtiles": 0, "negative_pixels_zeroed": 0, "people": {}}
    for i in range(int(round(10 / SUB))):
        sx0, sy0 = x0 + i * SUB, y0 + row * SUB
        if sy0 >= 89.09 or sy0 + SUB <= -89.09:
            continue
        t = time.time()
        r = one_sub(layers, trees, countries, (sx0, sy0, sx0 + SUB, sy0 + SUB), raster)
        if r is None:
            continue
        out["subtiles"] += 1
        out["negative_pixels_zeroed"] += r.pop("neg")
        for v, d in r.items():
            acc = out["people"].setdefault(v, {})
            for k, x in d.items():
                acc[k] = acc.get(k, 0.0) + x
        print(f"  tile {tile} sub ({sx0},{sy0}) {time.time() - t:.0f}s", flush=True)
    return out


def _clean(part, keep_box):
    """Clip to keep_box, validate the clipped pieces, keep polygonal parts (edge_tests.py)."""
    import numpy as np
    import shapely
    if len(part) == 0:
        return shapely.Polygon()
    bx0, by0, bx1, by1 = keep_box.bounds
    part = shapely.clip_by_rect(part, bx0, by0, bx1, by1)
    part = shapely.get_parts(shapely.make_valid(part[~shapely.is_empty(part)]))
    part = part[np.isin(shapely.get_type_id(part), [3, 6])]
    part = shapely.intersection(part, keep_box)
    part = shapely.get_parts(part[~shapely.is_empty(part)])
    part = part[np.isin(shapely.get_type_id(part), [3, 6])]
    return shapely.union_all(part) if len(part) else shapely.Polygon()


def _polys(geom):
    """Polygonal parts only, without degenerate slivers (exactextract miscounts them)."""
    import numpy as np
    import shapely
    parts = shapely.get_parts(shapely.get_parts(geom))
    parts = parts[np.isin(shapely.get_type_id(parts), [3])]
    parts = parts[shapely.area(parts) > 1e-10]
    return shapely.multipolygons(parts) if len(parts) else shapely.Polygon()


def paper_cells(U_big, sub_bbox):
    """Fajardo et al.'s rule: union of 5 km Mollweide cells at least half covered by U_big,
    returned in lon/lat. Cells are on a grid anchored at the Mollweide origin."""
    import numpy as np
    import shapely
    from pyproj import Transformer
    if U_big.is_empty:
        return shapely.Polygon()
    fwd = Transformer.from_crs("EPSG:4326", MOLL, always_xy=True)
    inv = Transformer.from_crs(MOLL, "EPSG:4326", always_xy=True)
    to_m = lambda g: shapely.transform(g, lambda c: np.column_stack(fwd.transform(c[:, 0], c[:, 1])))
    to_ll = lambda g: shapely.transform(g, lambda c: np.column_stack(inv.transform(c[:, 0], c[:, 1])))
    # The 0.2-degree margin can reach past +-180 longitude near the antimeridian, where the
    # Mollweide projection returns inf; clip to the valid range first.
    E = 1e-9
    U_big = shapely.clip_by_rect(U_big, -180 + E, -90 + E, 180 - E, 90 - E)
    if U_big.is_empty:
        return shapely.Polygon()
    Um = shapely.make_valid(to_m(shapely.segmentize(U_big, 0.01)))
    x0, y0, x1, y1 = sub_bbox
    Bm = to_m(shapely.segmentize(shapely.box(max(x0, -180 + E), max(y0, -90 + E),
                                             min(x1, 180 - E), min(y1, 90 - E)), 0.01))
    bm = Bm.bounds
    c = PAPER_CELL_M
    xs = np.arange(math.floor(bm[0] / c), math.ceil(bm[2] / c)) * c
    ys = np.arange(math.floor(bm[1] / c), math.ceil(bm[3] / c)) * c
    if len(xs) == 0 or len(ys) == 0:
        return shapely.Polygon()
    X, Y = np.meshgrid(xs, ys)
    X, Y = X.ravel(), Y.ravel()
    boxes = shapely.box(X, Y, X + c, Y + c)
    hit = shapely.STRtree(boxes).query(Um, predicate="intersects")
    if len(hit) == 0:
        return shapely.Polygon()
    hit = np.unique(hit)
    from shapely.errors import GEOSException

    # Um is a dissolved union, so its polygon parts do not overlap and a cell's covered area is
    # the sum over the parts that touch it. Indexing the parts keeps each cell's work local
    # (clipping the whole union per cell took 52 minutes on one dense 2-degree subtile).
    parts = shapely.get_parts(Um)
    parts = parts[np.isin(shapely.get_type_id(parts), [3])]
    ptree = shapely.STRtree(parts)

    def cell_area(k):
        cell = shapely.box(X[k], Y[k], X[k] + c, Y[k] + c)
        cand = parts[ptree.query(cell, predicate="intersects")]
        if len(cand) == 0:
            return 0.0
        try:
            return float(shapely.area(shapely.intersection(cand, cell)).sum())
        except GEOSException:
            return float(shapely.area(shapely.intersection(cand, cell, grid_size=1.0)).sum())

    covered = np.array([cell_area(k) for k in hit])
    keep = hit[covered >= PAPER_THRESHOLD * c * c]
    if len(keep) == 0:
        return shapely.Polygon()
    # Only the part inside this subtile is used (one_sub clips to it), and cells at the edge of
    # the Mollweide ellipse reach outside it, where the inverse projection is undefined.
    P = shapely.intersection(shapely.union_all(boxes[keep]), shapely.make_valid(Bm))
    if P.is_empty:
        return shapely.Polygon()
    return shapely.make_valid(to_ll(shapely.segmentize(P, 500.0)))


def one_sub(layers, trees, countries, bbox, raster: str):
    import geopandas as gpd
    import numpy as np
    import rasterio
    import shapely
    from exactextract import exact_extract
    from rasterio.features import rasterize
    from rasterio.io import MemoryFile
    from rasterio.windows import Window

    x0, y0, x1, y1 = bbox
    box = shapely.box(x0, y0, x1, y1)
    big = shapely.box(x0 - MARGIN, max(-90, y0 - MARGIN), x1 + MARGIN, min(90, y1 + MARGIN))
    U = {}
    for k in ("w", "wpp", "o"):
        U[k] = _clean(layers[k][trees[k].query(big, predicate="intersects")], big)
    union_big = shapely.union(U["w"], U["o"])
    union_pp_big = shapely.union(U["wpp"], U["o"])
    clip = lambda gm: _polys(shapely.intersection(shapely.make_valid(gm), box))
    geoms = {
        "exact_wdpa": clip(U["w"]),
        "exact_oecm": clip(U["o"]),
        "exact_union": clip(union_big),
        "exact_union_pp": clip(union_pp_big),
        "paper_union": clip(paper_cells(union_big, bbox)),
        "paper_union_pp": clip(paper_cells(union_pp_big, bbox)),
    }

    pad = 0.002
    with rasterio.open(raster) as src:
        T = src.transform
        c0 = math.floor((x0 - pad - T.c) / T.a)
        c1 = math.ceil((x1 + pad - T.c) / T.a)
        r0 = math.floor((min(y1 + pad, 89.09) - T.f) / T.e)
        r1 = math.ceil((max(y0 - pad, -89.09) - T.f) / T.e)
        w = Window(c0, r0, c1 - c0, r1 - r0)
        a = src.read(1, window=w, boundless=True, fill_value=0).astype("float64")
        tr = src.window_transform(w)
        prof = src.profile
    neg = int((a < 0).sum())
    a[a < 0] = 0
    a[~np.isfinite(a)] = 0

    # Country of each pixel by its centre; 0 = none.
    cg, cc = countries
    near = shapely.intersects(cg, big) if len(cg) else np.zeros(0, bool)
    codes = [""] + list(cc[near])
    shapes = [(gm, i + 1) for i, gm in enumerate(cg[near]) if not gm.is_empty]
    cid = (rasterize(shapes, out_shape=a.shape, transform=tr, fill=0, all_touched=False,
                     dtype="int32") if shapes else np.zeros(a.shape, "int32"))

    rows_i, cols_i = np.indices(a.shape)
    xs = tr.c + (cols_i + 0.5) * tr.a
    ys = tr.f + (rows_i + 0.5) * tr.e
    inside = (xs >= x0) & (xs < x1) & (ys >= y0) & (ys < y1)

    def by_country(weights_flat):
        s = np.bincount(cid.ravel(), weights=weights_flat, minlength=len(codes))
        return {codes[i]: float(v) for i, v in enumerate(s) if v}

    res = {"total": by_country(np.where(inside, a, 0).ravel()), "neg": neg}
    names = [k for k in VARIANTS if not geoms[k].is_empty]
    for k in VARIANTS:
        res[k] = {}
    if names:
        prof.update(driver="GTiff", height=a.shape[0], width=a.shape[1], transform=tr,
                    dtype="float64", nodata=None, tiled=False, compress=None,
                    blockxsize=None, blockysize=None)
        with MemoryFile() as mf:
            with mf.open(**{k: v for k, v in prof.items() if v is not None}) as dst:
                dst.write(a, 1)
            with mf.open() as ds:
                gdf = gpd.GeoDataFrame({"v": names}, geometry=[geoms[k] for k in names], crs="EPSG:4326")
                stats = exact_extract(ds, gdf, ["cell_id", "coverage"], include_cols=["v"],
                                      output="pandas")
                for _, r in stats.iterrows():
                    cells = np.asarray(r["cell_id"], dtype=np.int64)
                    cov = np.asarray(r["coverage"], dtype=np.float64)
                    if len(cells) == 0:
                        continue
                    wflat = np.zeros(a.size)
                    np.add.at(wflat, cells, a.ravel()[cells] * cov)
                    res[r.v] = by_country(wflat)
    return res


# ----------------------------------------------------------------------------- reduce
def reduce(results_dir: str, countries: str, tile_list: str, out_parquet: str) -> None:
    import duckdb
    import pandas as pd
    rows = int(round(10 / SUB))
    tiles = [int(t) for t in Path(tile_list).read_text().split()]
    want = {(t, r) for t in tiles for r in range(rows)}
    got, acc = set(), {}
    for f in Path(results_dir).glob("tile-*-row-*.json"):
        d = json.loads(f.read_text())
        got.add((d["tile"], d["row"]))
        for v, per in d.get("people", {}).items():
            for cc, x in per.items():
                acc[(cc, v)] = acc.get((cc, v), 0.0) + x
    missing = sorted(want - got)
    print(f"{len(got)} of {len(want)} tile-rows present; missing {missing[:20]}", flush=True)
    assert not missing, "incomplete run: re-run the missing indexes before reducing"
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
    names = dict(con.execute(f"SELECT country, name_en FROM read_parquet('{countries}')").fetchall())
    ccs = sorted({cc for cc, _ in acc})
    cols = ("total",) + VARIANTS
    df = pd.DataFrame([{"country": cc or None, "name": names.get(cc) if cc else "(no country: centre offshore)",
                        **{v: round(acc.get((cc, v), 0.0), 1) for v in cols}} for cc in ccs])
    world = {"country": "WORLD", "name": "World", **{v: round(df[v].sum(), 1) for v in cols}}
    df = pd.concat([pd.DataFrame([world]), df], ignore_index=True)
    df.to_parquet(out_parquet, index=False)
    print(df.head(1).T.to_string(), flush=True)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "prep":
        prep(*sys.argv[2:6])
    elif mode == "run":
        run(*sys.argv[2:5])
    elif mode == "reduce":
        reduce(*sys.argv[2:6])
