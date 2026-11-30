#!/usr/bin/env python3
"""Regression tests for scripts/verify-stac.py.

Motivated by a near-miss: `check_hex_row_uniqueness` shipped keying each row on
`h3:native_resolution`, which reported **77,991,738 duplicate rows on WDPA against a true
count of 0** — WDPA caps its 1,297 largest features at h8, leaving h9 NULL on 37.5% of
rows, and `COUNT(DISTINCT)` drops NULL keys. Had that been trusted, the "fix" would have
rewritten a 208M-row asset for no reason. It was caught by eyeballing an implausible
number, which is not a control.

These checks are also unexercised by the STAC CI, which verifies published catalog
artifacts rather than the verifier itself.

Stdlib `unittest` only, no network: static checks take a plain `doc` dict, and the
data-backed check takes a stub MCP client. The DuckDB test is skipped when duckdb is
unavailable (the CI runner installs nothing), but runs locally and is the one that proves
NULL-safety against real rows rather than asserting on SQL text.

Run: python3 -m unittest discover -s tests -v
"""
import importlib.util
import pathlib
import re
import unittest

_SRC = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "verify-stac.py"
_spec = importlib.util.spec_from_file_location("verify_stac", _SRC)
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

HEX_HREF = "https://s3-west.nrp-nautilus.io/public-x/d/hex/h0=*/data_0.parquet"
PARQUET = "application/x-parquet"


def hex_asset(cols, href=HEX_HREF, **kw):
    a = {"href": href, "type": PARQUET,
         "table:columns": [{"name": c, "type": "uint64"} for c in cols]}
    a.update(kw)
    return a


class StubMCP:
    """Records the SQL it is asked for and replays canned rows."""

    def __init__(self, rows=None, raise_exc=None):
        self.rows, self.raise_exc, self.sql = rows or [], raise_exc, []

    def query(self, sql):
        self.sql.append(sql)
        if self.raise_exc:
            raise self.raise_exc
        return self.rows


class HexRowUniquenessSQL(unittest.TestCase):
    """The NULL-safety is in the generated SQL, so assert on the SQL itself."""

    def _sql_for(self, cols):
        doc = {"assets": {"d-hex": hex_asset(cols, **{"h3:native_resolution": 9})}}
        mcp = StubMCP(rows=[{"total": 10, "pairs": 10}])
        vs.check_hex_row_uniqueness(doc, mcp)
        self.assertEqual(len(mcp.sql), 1)
        return mcp.sql[0]

    def test_keys_on_coalesce_not_native_resolution(self):
        # THE regression: h9 is native but NULL on many rows; the key must fall back
        # through the coarser columns instead of keying on h9 alone.
        sql = self._sql_for(["_cng_fid", "h9", "h8", "h0"])
        self.assertIn("COALESCE(", sql)
        for h in ("h9", "h8", "h0"):
            self.assertIn(f'"{h}"::VARCHAR', sql)
        # a bare native-column key is exactly the bug — it must not appear
        self.assertNotIn('COUNT(DISTINCT ("h9"::VARCHAR', sql)

    def test_coalesce_order_is_finest_to_coarsest(self):
        sql = self._sql_for(["_cng_fid", "h0", "h8", "h10", "h9"])
        order = [sql.index(f'"{h}"::VARCHAR') for h in ("h10", "h9", "h8", "h0")]
        self.assertEqual(order, sorted(order),
                         "COALESCE must try the finest cell first, else a row's key is a "
                         "coarser cell and distinct children collapse together")

    def test_all_null_row_stays_countable(self):
        # Without a literal fallback the whole key is NULL and COUNT(DISTINCT) drops the
        # row, which is how the WDPA false positive arose in the first place.
        self.assertIn("'none'", self._sql_for(["_cng_fid", "h9", "h8", "h0"]))


class HexRowUniquenessBehaviour(unittest.TestCase):
    def _findings(self, cols, rows, **asset_kw):
        doc = {"assets": {"d-hex": hex_asset(cols, **asset_kw)}}
        return vs.check_hex_row_uniqueness(doc, StubMCP(rows=rows))

    def test_clean_asset_reports_nothing(self):
        self.assertEqual(self._findings(["_cng_fid", "h10", "h0"],
                                        [{"total": 100, "pairs": 100}]), [])

    def test_duplicates_are_hard(self):
        f = self._findings(["_cng_fid", "h10", "h0"], [{"total": 100, "pairs": 90}])
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].code, "hex-duplicate-feature-cell-rows")
        self.assertEqual(f[0].severity, vs.HARD)
        self.assertIn("10", f[0].message)

    def test_asset_without_cng_fid_is_skipped_not_queried(self):
        # raster reduce / per-cell aggregation: no (feature, cell) grain to check
        doc = {"assets": {"d-hex": hex_asset(["h10", "h0"])}}
        mcp = StubMCP(rows=[{"total": 100, "pairs": 1}])
        self.assertEqual(vs.check_hex_row_uniqueness(doc, mcp), [])
        self.assertEqual(mcp.sql, [], "must not query an asset it cannot judge")

    def test_mcp_failure_is_hard_not_advisory(self):
        # POLICY CHANGE (data-workflows#509): this used to be ADVISORY. A HARD gate that
        # could not execute leaves the collection UNVERIFIED, and reporting that softly is
        # exactly how an unchecked collection reads as a pass — iucn/iucn-ranges-2025 died
        # on a truncated MCP read, exited 1 with no [HARD] line, and the sweep harness
        # recorded it CLEAN. MCPClient.query retries once, so a transient blip does not
        # reach here.
        doc = {"assets": {"d-hex": hex_asset(["_cng_fid", "h10", "h0"])}}
        f = vs.check_hex_row_uniqueness(doc, StubMCP(raise_exc=vs.MCPError("boom")))
        self.assertEqual([x.severity for x in f], [vs.HARD])
        self.assertEqual([x.code for x in f], ["hex-row-uniqueness-check-failed"])

    def test_documented_multirow_case_is_accepted(self):
        f = self._findings(
            ["_cng_fid", "h10", "h0"], [{"total": 100, "pairs": 90}],
            description="This asset intentionally holds multiple rows per feature.")
        self.assertEqual(f, [])


@unittest.skipUnless(importlib.util.find_spec("duckdb"), "duckdb not installed")
class HexRowUniquenessAgainstRealRows(unittest.TestCase):
    """Execute the generated SQL against synthetic rows — proves NULL-safety for real,
    rather than trusting that the SQL text looks right."""

    def _run(self, rows_sql, cols):
        import duckdb
        captured = {}

        class Exec:
            def query(self, sql):
                con = duckdb.connect()
                con.execute(f"CREATE TABLE t AS {rows_sql}")
                # the check reads from read_parquet('...'); point it at our table instead
                sql = sql.replace(
                    f"read_parquet('s3://public-x/d/hex/h0=*/data_0.parquet')", "t")
                captured["sql"] = sql
                cur = con.execute(sql)
                names = [d[0] for d in cur.description]
                return [dict(zip(names, r)) for r in cur.fetchall()]

        doc = {"assets": {"d-hex": hex_asset(cols, **{"h3:native_resolution": 9})}}
        return vs.check_hex_row_uniqueness(doc, Exec())

    def test_null_native_column_is_not_a_duplicate(self):
        # The WDPA shape: 3 rows whose native h9 is NULL but whose h8 is populated and
        # distinct. Keying on h9 alone counts them as 2 duplicates; keying on the finest
        # non-NULL cell correctly finds none.
        rows = ("SELECT * FROM (VALUES "
                "(1::BIGINT, NULL::UBIGINT, 10::UBIGINT, 1::UBIGINT), "
                "(2, NULL, 11, 1), "
                "(3, NULL, 12, 1), "
                "(4, 900, 13, 1)) t(_cng_fid, h9, h8, h0)")
        self.assertEqual(self._run(rows, ["_cng_fid", "h9", "h8", "h0"]), [],
                         "NULL native cells must not read as duplicates (WDPA regression)")

    def test_real_duplicate_is_still_detected(self):
        rows = ("SELECT * FROM (VALUES "
                "(1::BIGINT, 900::UBIGINT, 10::UBIGINT, 1::UBIGINT), "
                "(1, 900, 10, 1), "
                "(2, 901, 10, 1)) t(_cng_fid, h9, h8, h0)")
        f = self._run(rows, ["_cng_fid", "h9", "h8", "h0"])
        self.assertEqual([x.code for x in f], ["hex-duplicate-feature-cell-rows"])


class ColumnDescriptionConsistency(unittest.TestCase):
    def test_divergent_text_is_flagged_and_names_the_winner(self):
        doc = {"assets": {
            "d-parquet": {"href": "https://x/d.parquet", "type": PARQUET,
                          "table:columns": [{"name": "h10", "description": "first text"}]},
            "d-hex": {"href": HEX_HREF, "type": PARQUET,
                      "table:columns": [{"name": "h10", "description": "second text"}]},
        }}
        f = vs.check_column_description_consistency(doc)
        self.assertEqual([x.code for x in f], ["column-description-divergent"])
        self.assertEqual(f[0].severity, vs.HARD)  # promoted from ADVISORY in #532
        self.assertIn("d-parquet", f[0].message)  # first-seen wins

    def test_identical_text_is_fine(self):
        col = {"name": "h10", "description": "same text"}
        doc = {"assets": {
            "a": {"href": "https://x/a.parquet", "type": PARQUET, "table:columns": [col]},
            "b": {"href": HEX_HREF, "type": PARQUET, "table:columns": [dict(col)]},
        }}
        self.assertEqual(vs.check_column_description_consistency(doc), [])

    def test_missing_description_is_not_disagreement(self):
        # a lean PMTiles asset omits prose by standard; omitting is not disagreeing
        doc = {"assets": {
            "d-parquet": {"href": "https://x/d.parquet", "type": PARQUET,
                          "table:columns": [{"name": "ACCESS_TYP", "description": "text"}]},
            "d-pmtiles": {"href": "https://x/d.pmtiles", "type": "application/vnd.pmtiles",
                          "table:columns": [{"name": "ACCESS_TYP", "values": ["a", "b"]}]},
        }}
        self.assertEqual(vs.check_column_description_consistency(doc), [])


class PerCellAggregationExemption(unittest.TestCase):
    """A per-cell aggregation has no feature dimension, so `_cng_fid` is meaningless on it
    — but a genuine vector hex missing its id must still fail."""

    def _doc(self, hex_cols):
        return {"assets": {
            "d-parquet": {"href": "https://x/d.parquet", "type": PARQUET, "table:columns": [
                {"name": "_cng_fid"}, {"name": "GEOID"}, {"name": "Acres"},
                {"name": "geom", "type": "geometry"}]},
            "d-hex-weights": hex_asset(hex_cols, href=(
                "https://s3-west.nrp-nautilus.io/public-x/d/hex-weights/h0=*/data_0.parquet")),
        }}

    def test_derived_percell_asset_is_exempt(self):
        f = vs.check_cng_fid(self._doc(["h10", "h9", "h8", "w1", "w2", "nland", "h0"]))
        self.assertEqual([x.code for x in f], [])

    def test_vector_hex_carrying_source_attrs_still_hard_fails(self):
        f = vs.check_cng_fid(self._doc(["h10", "h9", "GEOID", "Acres", "h0"]))
        self.assertEqual([x.code for x in f], ["cng-fid-missing"])
        self.assertEqual(f[0].severity, vs.HARD)

    def _multiyear_doc(self, hex_cols):
        return {"assets": {
            "d-parquet": {"href": "https://x/d.parquet", "type": PARQUET, "table:columns": [
                {"name": "_cng_fid"}, {"name": "cntry_iso3"}, {"name": "year"},
                {"name": "geom", "type": "geometry"}]},
            "d-hex": hex_asset(hex_cols, href=(
                "https://s3-west.nrp-nautilus.io/public-x/d/hex/h0=*/data_0.parquet")),
        }}

    def test_percell_timeseries_sharing_only_year_is_exempt(self):
        # data-workflows#443: one row per (year, cell); `year` is a period key, not a
        # carried-over feature attribute
        f = vs.check_cng_fid(self._multiyear_doc(
            ["year", "mangrove_km2", "mangrove_fraction", "h8", "h0"]))
        self.assertEqual([x.code for x in f], [])

    def test_vector_hex_with_year_and_source_attrs_still_hard_fails(self):
        f = vs.check_cng_fid(self._multiyear_doc(["year", "cntry_iso3", "h8", "h0"]))
        self.assertEqual([x.code for x in f], ["cng-fid-missing"])


class HexDerivedSourceExemption(unittest.TestCase):
    """#774: a per-cell hex that is the SOURCE of polygons dissolved from it has no
    per-feature id; a genuine vector hex missing `_cng_fid` must still HARD-fail."""

    HEX = "https://s3-west.nrp-nautilus.io/public-x/band/hex/h0=*/data_0.parquet"
    HEX_COLS = ["h8", "ECO_CODE", "ECOREGION", "side", "dist_km", "depth_m", "h0"]

    def _doc(self, flat_cols, hex_cols=None, pmtiles_cols=None):
        assets = {
            "band-parquet": {"href": "https://x/band.parquet", "type": PARQUET,
                             "table:columns": [{"name": c} for c in flat_cols]
                             + [{"name": "geom", "type": "geometry"}]},
            "band-hex": hex_asset(hex_cols or self.HEX_COLS, href=self.HEX),
        }
        if pmtiles_cols is not None:
            assets["band-pmtiles"] = {"href": "https://x/band.pmtiles",
                                      "type": "application/vnd.pmtiles",
                                      "table:columns": [{"name": c} for c in pmtiles_cols]}
        return {"assets": assets}

    DERIVED = ["_cng_fid", "ECO_CODE", "ECOREGION", "side", "dist_min_km", "dist_max_km", "area_km2"]

    def test_hex_that_is_the_source_is_exempt(self):
        f = vs.check_cng_fid(self._doc(self.DERIVED, pmtiles_cols=self.DERIVED))
        self.assertEqual([x.code for x in f], [])

    def test_conversion_hex_missing_fid_still_hard_fails(self):
        # the hex carries every flat attribute forward: a normal conversion missing its id
        f = vs.check_cng_fid(self._doc(["_cng_fid", "ECO_CODE", "side"],
                                       hex_cols=["ECO_CODE", "side", "h8", "h0"]))
        self.assertEqual([x.code for x in f], ["cng-fid-missing"])
        self.assertEqual(f[0].severity, vs.HARD)

    def test_flat_without_its_own_fid_grants_no_exemption(self):
        f = vs.check_cng_fid(self._doc([c for c in self.DERIVED if c != "_cng_fid"]))
        self.assertEqual(sorted(x.code for x in f), ["cng-fid-missing", "cng-fid-missing"])

    def test_any_vector_asset_the_hex_could_be_converted_from_blocks_it(self):
        # a PMTiles whose attributes are all on the hex keeps the hex a plausible conversion
        f = vs.check_cng_fid(self._doc(self.DERIVED, pmtiles_cols=["_cng_fid", "ECO_CODE", "side"]))
        self.assertEqual([x.code for x in f], ["cng-fid-missing"])


class ScriptedMCP:
    """Replays canned rows keyed by a substring of the SQL (first match wins), so a check
    that issues several different queries gets a different answer for each. Raises on an
    unmatched query, so a test that forgets to script one fails loudly."""

    def __init__(self, responses):
        self.responses = list(responses)  # [(substr, rows), ...]
        self.sql = []

    def query(self, sql):
        self.sql.append(sql)
        for substr, rows in self.responses:
            if substr in sql:
                return rows
        raise AssertionError(f"unscripted query: {sql}")


class TruncationGuard(unittest.TestCase):
    """The MCP caps output at a 50-row markdown preview; consuming it as complete is how
    check_declared_schema_matches_data fabricated ~110 'absent' columns (#509). The client
    must refuse a truncated preview rather than silently return a partial row set."""

    @staticmethod
    def _result(text):
        return {"content": [{"type": "text", "text": text}]}

    def test_truncated_preview_raises(self):
        text = ("| name |\n|:--|\n| a |\n| b |\n\n"
                "⚠️ Showing the first 50 rows only — this is a preview, not the full result.")
        with self.assertRaises(vs.MCPError):
            vs._rows_from_tool_result(self._result(text))

    def test_full_result_parses(self):
        text = "| name | nf |\n|:--|--:|\n| a | 2 |\n| b | 2 |"
        self.assertEqual(vs._rows_from_tool_result(self._result(text)),
                         [{"name": "a", "nf": "2"}, {"name": "b", "nf": "2"}])


# --- #534: declared STAC schema vs actual parquet schema (per file) ---------

def _schema_doc(declared, href=HEX_HREF):
    return {"assets": {"d-hex": {"href": href, "type": PARQUET,
                                 "table:columns": [{"name": n} for n in declared]}}}


def _present(name_nf):
    """Expand a {name: files_present} map into synthetic parquet_schema rows
    (name, file_name, type). The total file count is COUNT(DISTINCT file_name), so the
    scenario must include a column present in every file (the common case)."""
    rows = []
    for name, nf in name_nf.items():
        for i in range(nf):
            rows.append((name, f"f{i}", "INT"))
    return rows


@unittest.skipUnless(importlib.util.find_spec("duckdb"), "duckdb not installed")
class DeclaredSchemaMatch(unittest.TestCase):
    """The declared-vs-present set difference is computed IN SQL (so the MCP's 50-row
    preview cap can't drop wide-schema columns and fabricate 'absent' findings, #509).
    These run that real SQL against a synthetic parquet_schema relation."""

    def _run(self, name_nf, declared, href=HEX_HREF, raw_rows=None):
        import duckdb
        rows = raw_rows if raw_rows is not None else _present(name_nf)
        vals = ", ".join(
            "('%s','%s',%s)" % (n, f, "NULL" if t is None else "'%s'" % t)
            for (n, f, t) in rows)
        repl = "(SELECT * FROM (VALUES %s) _s(name, file_name, type))" % vals

        class Exec:
            def query(self, sql):
                con = duckdb.connect()
                sql2 = re.sub(r"parquet_schema\('[^']*'\)", lambda m: repl, sql)
                cur = con.execute(sql2)
                names = [d[0] for d in cur.description]
                return [dict(zip(names, r)) for r in cur.fetchall()]

        return vs.check_declared_schema_matches_data(_schema_doc(declared, href), Exec())

    def test_clean_reports_nothing(self):
        # h0 is a path partition key (from /h0=*/), so it is legitimately skipped.
        f = self._run({"_cng_fid": 2, "rfb": 2}, ["_cng_fid", "rfb", "h0"])
        self.assertEqual(f, [])

    def test_declared_absent_everywhere_is_hard(self):
        f = self._run({"_cng_fid": 2}, ["_cng_fid", "ghost"])
        self.assertEqual([x.code for x in f], ["declared-column-absent"])
        self.assertEqual(f[0].severity, vs.HARD)
        self.assertIn("ghost", f[0].message)

    def test_heterogeneous_hole_is_hard_and_counts_files(self):
        # THE #520 case: _cng_fid present in only some files.
        f = self._run({"_cng_fid": 99, "rfb": 121}, ["_cng_fid", "rfb"])
        self.assertEqual([x.code for x in f], ["declared-column-heterogeneous"])
        self.assertEqual(f[0].severity, vs.HARD)
        self.assertIn("22 of 121", f[0].message)

    def test_undocumented_extra_is_advisory(self):
        f = self._run({"_cng_fid": 2, "surprise": 2}, ["_cng_fid"])
        self.assertEqual([x.code for x in f], ["undocumented-column"])
        self.assertEqual(f[0].severity, vs.ADVISORY)
        self.assertIn("surprise", f[0].message)

    def test_partition_key_absent_from_footer_is_not_flagged(self):
        # Mutation guard: a partition key lives in the PATH, not the footer. Declaring h0
        # while parquet_schema shows no h0 must NOT read as an absent column.
        f = self._run({"_cng_fid": 2}, ["_cng_fid", "h0"])
        self.assertEqual(f, [])

    def test_geometry_column_is_skipped(self):
        # geometry may be writer-named differently; skip it both directions.
        f = self._run({"_cng_fid": 1}, ["_cng_fid", "geom"], href="https://x/d.parquet")
        self.assertEqual(f, [])

    def test_nested_list_column_is_present_not_absent(self):
        # A top-level LIST column (`country_codes VARCHAR[]`) is a parquet GROUP node with
        # physical type NULL; its only leaf is the internal `element`. Declaring it must NOT
        # read as absent (data-workflows#509: iucn-taxonomy, Overture names/sources).
        raw = [("_cng_fid", "f0", "INT"),
               ("country_codes", "f0", None),   # LIST group node
               ("list", "f0", None), ("element", "f0", "BYTE_ARRAY")]
        f = self._run({}, ["_cng_fid", "country_codes"], raw_rows=raw)
        self.assertEqual(f, [])

    def test_multilevel_partition_key_not_flagged(self):
        # Two-level hive partition Z=*/h0=*: both keys are path-supplied, so declaring `h0`
        # must not read as absent (the consecutive partitions share a slash, #509).
        self.assertEqual(
            vs._partition_keys("https://x/glwd/class-area-hex/Z=*/h0=*/data_0.parquet"),
            {"z", "h0"})
        raw = [("area_ha", "f0", "INT")]   # file stores neither Z nor h0
        f = self._run({}, ["area_ha", "h0"], raw_rows=raw,
                      href="https://x/glwd/class-area-hex/Z=*/h0=*/data_0.parquet")
        self.assertEqual(f, [])

    def test_wide_schema_is_not_truncated(self):
        # #509 regression: 160 present+declared columns must all read present. A row-parsed
        # 50-row preview would fabricate ~110 'absent' findings here.
        wide = {f"col{i}": 1 for i in range(160)}
        f = self._run(wide, [f"col{i}" for i in range(160)], href="https://x/d.parquet")
        self.assertEqual(f, [])


# --- #535: a vector hex must hold every feature of its flat GeoParquet -------

FLAT_HREF = "https://s3-west.nrp-nautilus.io/public-x/d/d.parquet"


def _cov_doc(hex_cols=("_cng_fid", "h10", "h0"), with_flat=True, **hex_kw):
    assets = {"d-hex": hex_asset(list(hex_cols), **hex_kw)}
    if with_flat:
        assets["d-parquet"] = {"href": FLAT_HREF, "type": PARQUET,
            "table:columns": [{"name": "_cng_fid"}, {"name": "geom", "type": "geometry"}]}
    return {"assets": assets}


def _cov_mcp(flat_n, hex_d, hex_nulls=0):
    return ScriptedMCP([
        ("COUNT(*) AS n FROM read_parquet", [{"n": flat_n}]),
        ("COUNT(DISTINCT _cng_fid) AS d", [{"d": hex_d, "nulls": hex_nulls}]),
    ])


class HexHoldsAllFeatures(unittest.TestCase):
    def test_equal_counts_report_nothing(self):
        self.assertEqual(
            vs.check_hex_holds_all_features(_cov_doc(), _cov_mcp(105, 105)), [])

    def test_short_hex_is_hard(self):
        # THE #520 case: hex holds 104 of 105.
        f = vs.check_hex_holds_all_features(_cov_doc(), _cov_mcp(105, 104))
        self.assertEqual([x.code for x in f], ["hex-missing-features"])
        self.assertEqual(f[0].severity, vs.HARD)
        self.assertIn("104 of 105", f[0].message)

    def test_raster_hex_without_cng_fid_is_skipped_not_queried(self):
        doc = _cov_doc(hex_cols=("h8", "h0"), with_flat=False)
        mcp = _cov_mcp(1, 1)
        self.assertEqual(vs.check_hex_holds_all_features(doc, mcp), [])
        self.assertEqual(mcp.sql, [], "must not query a raster-derived hex")

    def test_null_key_is_advisory_not_hard(self):
        f = vs.check_hex_holds_all_features(_cov_doc(), _cov_mcp(105, 90, hex_nulls=15))
        self.assertEqual([x.code for x in f], ["hex-coverage-unverifiable"])
        self.assertEqual(f[0].severity, vs.ADVISORY)

    def test_documented_shortfall_is_accepted(self):
        doc = _cov_doc(description="Two features are smaller than one cell and polyfill "
                                   "to zero cells, so are absent from the hex.")
        self.assertEqual(vs.check_hex_holds_all_features(doc, _cov_mcp(105, 103)), [])

    def test_singular_documented_shortfall_is_accepted(self):
        # data-workflows#509: census/acs-2020-2024/blockgroup documents its ONE missing
        # feature with a singular subject and an antimeridian cause, not "sub-cell". The
        # old plural-only pattern HARD-failed a correctly documented collection.
        doc = _cov_doc(description=(
            "NOTE: block group GEOID 020160001001 (Aleutians West, AK) is absent from the "
            "hex — its antimeridian-crossing geometry cannot be polyfilled; it is present "
            "in the GeoParquet/PMTiles assets."))
        self.assertEqual(vs.check_hex_holds_all_features(doc, _cov_mcp(105, 104)), [])

    def test_explicit_coverage_count_is_accepted(self):
        doc = _cov_doc(description="Hex covers 242,747 of 242,748 block groups.")
        self.assertEqual(vs.check_hex_holds_all_features(doc, _cov_mcp(105, 104)), [])

    def test_unrelated_prose_still_flags(self):
        # The broadened pattern must not accept an asset that merely mentions hex cells.
        doc = _cov_doc(description="One row per (feature, H3 cell) pair, partitioned by h0.")
        f = vs.check_hex_holds_all_features(doc, _cov_mcp(105, 104))
        self.assertEqual([x.code for x in f], ["hex-missing-features"])

    def test_extra_features_is_hard(self):
        f = vs.check_hex_holds_all_features(_cov_doc(), _cov_mcp(105, 106))
        self.assertEqual([x.code for x in f], ["hex-extra-features"])
        self.assertEqual(f[0].severity, vs.HARD)

    def test_multilayer_pairs_by_stem_not_any_two(self):
        # rfb short, vme complete: only rfb must be flagged, and rfb's hex must be compared
        # to rfb's flat (by stem), never to vme's.
        rfb_hex = "https://s3-west.nrp-nautilus.io/public-x/rfmo/rfb/hex/h0=*/data_0.parquet"
        vme_hex = "https://s3-west.nrp-nautilus.io/public-x/rfmo/vme/hex/h0=*/data_0.parquet"
        flat = lambda p: {"href": f"https://s3-west.nrp-nautilus.io/public-x/rfmo/{p}.parquet",
                          "type": PARQUET,
                          "table:columns": [{"name": "_cng_fid"}, {"name": "geom", "type": "geometry"}]}
        doc = {"assets": {
            "rfb-hex": hex_asset(["_cng_fid", "h8", "h0"], href=rfb_hex),
            "vme-hex": hex_asset(["_cng_fid", "h8", "h0"], href=vme_hex),
            "rfb-parquet": flat("rfb"), "vme-parquet": flat("vme"),
        }}
        mcp = ScriptedMCP([
            ("read_parquet('s3://public-x/rfmo/rfb.parquet')", [{"n": 105}]),
            ("read_parquet('s3://public-x/rfmo/vme.parquet')", [{"n": 50}]),
            ("rfb/hex/h0=*/data_0.parquet')", [{"d": 104, "nulls": 0}]),
            ("vme/hex/h0=*/data_0.parquet')", [{"d": 50, "nulls": 0}]),
        ])
        f = vs.check_hex_holds_all_features(doc, mcp)
        self.assertEqual([x.code for x in f], ["hex-missing-features"])
        self.assertIn("rfb-hex", f[0].message)
        self.assertIn("104 of 105", f[0].message)


class ValuesMatchDistinctArtifactTokens(unittest.TestCase):
    """A declared null/nan/none is a real category, not a missing-value artifact (#511).

    The filter that drops pandas/str(None) leakage from the ingested DISTINCT set must not
    fire on a token the schema itself declares — otherwise a genuine, populated category
    (WDPA NO_TAKE='None', 1,545 rows) is both hidden and reported as declared-but-absent.
    The decision is made in Python before the query, so assert on the generated SQL."""

    def _sql_for(self, values):
        asset = {"href": "https://s3-west.nrp-nautilus.io/public-x/d.parquet",
                 "type": PARQUET,
                 "table:columns": [{"name": "NO_TAKE", "type": "string",
                                    "values": values}]}
        doc = {"assets": {"d-parquet": asset}}
        mcp = StubMCP(rows=[])
        vs.check_values_match_distinct(doc, mcp)
        self.assertEqual(len(mcp.sql), 1)
        return mcp.sql[0]

    def test_undeclared_tokens_are_filtered(self):
        sql = self._sql_for(["All", "Part"]).lower()
        self.assertIn("not in ('null', 'nan', 'none')", sql)

    def test_declared_none_is_kept_on_ingested_side(self):
        sql = self._sql_for(["All", "Part", "None"]).lower()
        # 'none' must drop out of the exclusion so the ingested 'None' survives to match.
        self.assertIn("not in ('null', 'nan')", sql)
        self.assertNotIn("'none'", sql.split(") t(v)")[0].split("declared")[0])

    def test_all_artifact_tokens_declared_removes_exclusion(self):
        sql = self._sql_for(["Null", "NaN", "None", "Real"]).lower()
        # nothing left to exclude → no NOT IN artifact clause at all
        self.assertNotIn("not in ('null'", sql)
        self.assertNotIn("not in ('nan'", sql)
        self.assertNotIn("not in ('none'", sql)


class HexFidMatchesFlat(unittest.TestCase):
    """#549: a vector hex must carry the SAME _cng_fid numbering as its flat GeoParquet.
    Presence (#369) and cardinality (#535) both pass a renumbered hex; this joins on
    _cng_fid and asserts a shared witness attribute agrees. The query returns a single
    aggregate row, so a stub replaying that row exercises the finding logic."""

    def _doc(self, witness=True):
        flat_cols = [{"name": "_cng_fid", "type": "int64"}, {"name": "geom", "type": "geometry"}]
        hex_cols = ["_cng_fid", "h0"]
        if witness:
            flat_cols.insert(1, {"name": "GEOID", "type": "string"})
            hex_cols.insert(1, "GEOID")
        return {"assets": {
            "d-parquet": {"href": "https://s3-west.nrp-nautilus.io/public-x/d.parquet",
                          "type": PARQUET, "table:columns": flat_cols},
            "d-hex": hex_asset(hex_cols)}}

    def test_mismatch_is_hard(self):
        f = vs.check_hex_fid_matches_flat(self._doc(), StubMCP(rows=[{"n_join": 56, "mism": 56, "fdist": 56}]))
        self.assertEqual([x.code for x in f], ["hex-fid-mismatch"])
        self.assertEqual(f[0].severity, vs.HARD)

    def test_full_agreement_is_clean(self):
        f = vs.check_hex_fid_matches_flat(self._doc(), StubMCP(rows=[{"n_join": 56, "mism": 0, "fdist": 56}]))
        self.assertEqual(f, [])

    def test_constant_witness_is_advisory_not_hard(self):
        # fdist<=1: the witness can't distinguish a permutation, so never a false HARD.
        f = vs.check_hex_fid_matches_flat(self._doc(), StubMCP(rows=[{"n_join": 56, "mism": 56, "fdist": 1}]))
        self.assertEqual([x.code for x in f], ["hex-fid-identity-unverifiable"])
        self.assertEqual(f[0].severity, vs.ADVISORY)

    def test_no_shared_witness_is_advisory_and_unqueried(self):
        mcp = StubMCP(rows=[{"n_join": 1, "mism": 1, "fdist": 1}])
        f = vs.check_hex_fid_matches_flat(self._doc(witness=False), mcp)
        self.assertEqual([x.code for x in f], ["hex-fid-identity-unverifiable"])
        self.assertEqual(mcp.sql, [], "no witness → must not query")


class SelfHostedLicenseTerms(unittest.TestCase):
    """A licence link pointing at our OWN bucket means WE authored the terms, not upstream.
    Legitimate only for directly-contributed data with no published terms — a colleague's
    contribution with no citation, no attribution, no URL (data-workflows#579). Reported
    ADVISORY so the case stays visible in every audit instead of being re-litigated, and so
    it can never be mistaken for a verified upstream grant."""

    NRP = "https://s3-west.nrp-nautilus.io"

    def _doc(self, license_href=None, license_="proprietary", children=False):
        links = [
            {"rel": "self", "href": f"{self.NRP}/public-x/d/stac-collection.json"},
            {"rel": "root", "href": f"{self.NRP}/public-data/stac/catalog.json"},
            {"rel": "parent", "href": f"{self.NRP}/public-x/stac-collection.json"},
        ]
        if license_href:
            links.append({"rel": "license", "href": license_href, "type": "text/markdown"})
        if children:
            links.append({"rel": "child", "href": f"{self.NRP}/public-x/d/c/stac-collection.json"})
        return {"type": "Collection", "id": "d", "license": license_, "links": links}

    def test_self_hosted_terms_clears_hard_but_is_advisory(self):
        f = vs.check_license(self._doc(f"{self.NRP}/public-x/d/LICENSE.md"))
        self.assertEqual([x.code for x in f], ["license-terms-self-hosted"])
        self.assertEqual(f[0].severity, vs.ADVISORY)

    def test_copy_beside_upstream_link_is_silent(self):
        # #886: a published copy of the publisher's terms, alongside the publisher's own link.
        d = self._doc(f"{self.NRP}/public-x/d/terms.png")
        d["links"].append({"rel": "license", "href": "https://tnc.app.box.com/s/x"})
        self.assertEqual(vs.check_license(d), [])

    def test_upstream_terms_link_is_silent(self):
        # The ordinary case: terms hosted by the publisher. No finding at all.
        self.assertEqual(vs.check_license(self._doc("https://example.gov/terms")), [])

    def test_missing_link_is_still_hard(self):
        # The advisory must not have weakened the rule it sits beside.
        f = vs.check_license(self._doc(None))
        self.assertEqual([x.code for x in f], ["license-link-missing"])
        self.assertEqual(f[0].severity, vs.HARD)

    def test_meta_collection_exemption_survives(self):
        # 'other' + child links = the real licences live on the children.
        self.assertEqual(vs.check_license(self._doc(None, "other", children=True)), [])

    def test_advisory_fires_regardless_of_spdx_value(self):
        # Self-hosting terms under a real SPDX id is odd enough to surface too.
        f = vs.check_license(self._doc(f"{self.NRP}/public-x/d/LICENSE.md", "CC-BY-4.0"))
        self.assertIn("license-terms-self-hosted", [x.code for x in f])


class CatalogNotCollection(unittest.TestCase):
    """A STAC Catalog (the root) is structural — it has no license or extent, and the root
    has no parent. The Collection checks must skip it (data-workflows#509)."""

    def _root(self):
        root = "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json"
        return {"type": "Catalog", "id": "boettiger-lab-datasets", "links": [
            {"rel": "self", "href": root}, {"rel": "root", "href": root},
            {"rel": "child", "href": "https://s3-west.nrp-nautilus.io/public-x/stac-collection.json"}]}

    def test_catalog_needs_no_license(self):
        self.assertEqual(vs.check_license(self._root()), [])

    def test_catalog_needs_no_temporal_extent(self):
        self.assertEqual(vs.check_temporal_extent(self._root()), [])

    def test_root_needs_no_parent_link(self):
        self.assertEqual([f.code for f in vs.check_nav_links(self._root())], [])

    def test_non_root_still_needs_parent(self):
        d = {"type": "Collection", "license": "CC-BY-4.0", "links": [
            {"rel": "self", "href": "https://s3-west.nrp-nautilus.io/public-x/stac-collection.json"},
            {"rel": "root", "href": "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json"}]}
        self.assertIn("nav-parent-missing", [f.code for f in vs.check_nav_links(d)])


class TestMcpUnavailable(unittest.TestCase):
    """A server that cannot be reached fails a data run, but not a --no-data run (#897)."""

    def run_verify(self, do_data):
        import json, tempfile
        from unittest import mock

        class Dead:
            endpoint = "https://example.invalid/mcp"

            def initialize(self):
                raise vs.MCPError("HTTP Error 401: Unauthorized")

        doc = {"type": "Collection", "id": "x", "stac_version": "1.0.0", "description": "x",
               "license": "CC-BY-4.0", "links": [], "assets": {},
               "extent": {"spatial": {"bbox": [[0, 0, 1, 1]]},
                          "temporal": {"interval": [["2020-01-01T00:00:00Z", None]]}}}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(doc, f)
        with mock.patch.object(vs, "MCPClient", lambda *a, **k: Dead()):
            _, findings = vs.verify(f.name, do_data=do_data, do_recall=True)
        return [x for x in findings if x.code == "mcp-unavailable"]

    def test_data_run_fails(self):
        (f,) = self.run_verify(do_data=True)
        self.assertEqual(f.severity, vs.HARD)

    def test_no_data_run_stays_advisory(self):
        (f,) = self.run_verify(do_data=False)
        self.assertEqual(f.severity, vs.ADVISORY)

U = "https://s3-west.nrp-nautilus.io/public-ncp"


class ResolveCollectionUrl(unittest.TestCase):
    """--yaml targets resolve to the nearest enclosing collection that exists (#903)."""

    def resolve(self, dataset, live):
        return vs.resolve_collection_url("public-ncp", dataset, exists=lambda u: u in live)

    def test_own_collection_wins(self):
        live = {f"{U}/a/b/collection.json", f"{U}/a/collection.json"}
        self.assertEqual(self.resolve("a/b", live), f"{U}/a/b/collection.json")

    def test_parent_before_bucket_root(self):
        # carbon-total is an asset of invest-peru-2019, not of the bucket collection.
        live = {f"{U}/invest-peru-2019/collection.json", f"{U}/collection.json"}
        self.assertEqual(self.resolve("invest-peru-2019/carbon-total", live),
                         f"{U}/invest-peru-2019/collection.json")

    def test_bucket_root_last(self):
        live = {f"{U}/collection.json"}
        self.assertEqual(self.resolve("a/b/c", live), f"{U}/collection.json")

    def test_nothing_published_keeps_dataset_url(self):
        self.assertEqual(self.resolve("a/b", set()), f"{U}/a/b/collection.json")


class TargetsFromYaml(unittest.TestCase):
    def test_shell_continuation_and_prose_punctuation(self):
        text = (
            "gdal_translate in.tif s3://public-ncp/invest-peru-2019/carbon-total-cog.tif\\\n"
            "  --hex s3://public-ncp/invest-peru-2019/carbon-total/hex/\\\n"
            "# see s3://public-ncp/invest-peru-2019/habitat-quality.parquet).\n"
        )
        self.assertEqual(vs.targets_from_yaml(text), {
            ("public-ncp", "invest-peru-2019/carbon-total"),
            ("public-ncp", "invest-peru-2019/habitat-quality"),
        })

    def test_checksums_and_hex_plan_belong_to_the_dataset(self):
        # cng-datasets 0.19+ plan and checksums manifests (#728)
        text = (
            "cng-datasets vector-plan --input s3://public-rivers/american-rivers/wse.parquet "
            "--output s3://public-rivers/american-rivers/wse/_hex_plan.parquet\n"
            "cng-datasets checksums s3://public-census/census-2025/roads.parquet "
            "--output s3://public-census/census-2025/roads.checksums.json\n"
        )
        self.assertEqual(vs.targets_from_yaml(text), {
            ("public-rivers", "american-rivers/wse"),
            ("public-census", "census-2025/roads"),
        })



class AssetNotUnderRaw(unittest.TestCase):
    """#721: a published asset never resolves into a raw/ prefix."""

    def codes(self, href):
        doc = {"assets": {"x-cog": {"href": href}}}
        return {f.code for f in vs.check_asset_not_under_raw(doc)}

    def test_bucket_raw_is_hard(self):
        self.assertEqual(self.codes(
            "https://s3-west.nrp-nautilus.io/public-population/raw/ghs-pop-2020-cog.tif"),
            {"asset-under-raw"})

    def test_nested_raw_is_hard(self):
        self.assertEqual(self.codes("s3://public-tpl/landvote/raw/Measures.csv"),
                         {"asset-under-raw"})

    def test_normal_location_passes(self):
        self.assertEqual(self.codes(
            "https://s3-west.nrp-nautilus.io/public-population/ghs-pop-2020-cog.tif"), set())

    def test_raw_in_a_file_name_passes(self):
        self.assertEqual(self.codes("s3://public-x/a/raw.parquet"), set())
        self.assertEqual(self.codes("s3://public-x/raw-counts/a.parquet"), set())

if __name__ == "__main__":
    unittest.main()


# --- #509: an MCP transport failure must not be scored as a pass -------------

class HexRowUniquenessPartitionFallback(unittest.TestCase):
    """data-workflows#577: the whole-asset COUNT(DISTINCT) cannot execute on the largest
    hexes (iucn/iucn-ranges-2025, 4,077,008,576 rows, reproducible IncompleteRead), which
    left them permanently UNVERIFIED. Falling back to a per-h0 sum is exact, because a
    (cell, _cng_fid) pair cannot span two h0 partitions."""

    class PartitionedMCP:
        """Fails the whole-asset query; answers per-partition ones."""

        def __init__(self, per_partition, h0s=("1", "2")):
            self.per_partition, self.h0s, self.sql = per_partition, h0s, []

        def query(self, sql):
            self.sql.append(sql)
            if "string_agg(DISTINCT h0" in sql:
                return [{"h0s": ",".join(self.h0s)}]
            if "h0=*" in sql:
                raise vs.MCPError("IncompleteRead")
            for v in self.h0s:
                if f"h0={v}" in sql:
                    return [self.per_partition[v]]
            raise AssertionError(f"unexpected SQL: {sql}")

    def _findings(self, per_partition, **asset_kw):
        doc = {"assets": {"d-hex": hex_asset(["_cng_fid", "h10", "h0"], **asset_kw)}}
        mcp = self.PartitionedMCP(per_partition)
        return vs.check_hex_row_uniqueness(doc, mcp), mcp

    def test_clean_asset_passes_via_fallback(self):
        f, mcp = self._findings({"1": {"total": 60, "pairs": 60},
                                 "2": {"total": 40, "pairs": 40}})
        self.assertEqual(f, [], "per-partition sum shows no duplicates")
        self.assertTrue(any("h0=1" in s for s in mcp.sql), "fallback must run per partition")

    def test_duplicates_still_hard_through_fallback(self):
        # The fallback must not become a way for a real defect to pass.
        f, _ = self._findings({"1": {"total": 60, "pairs": 55},
                               "2": {"total": 40, "pairs": 40}})
        self.assertEqual([x.code for x in f], ["hex-duplicate-feature-cell-rows"])
        self.assertEqual(f[0].severity, vs.HARD)
        self.assertIn("5", f[0].message)

    def test_non_glob_href_cannot_decompose_and_stays_hard(self):
        # Nothing to decompose: the finding must remain UNVERIFIED, not silently pass.
        doc = {"assets": {"d-hex": hex_asset(
            ["_cng_fid", "h10", "h0"],
            href="https://s3-west.nrp-nautilus.io/public-x/d/hex.parquet")}}
        f = vs.check_hex_row_uniqueness(doc, StubMCP(raise_exc=vs.MCPError("boom")))
        self.assertEqual([x.code for x in f], ["hex-row-uniqueness-check-failed"])
        self.assertEqual(f[0].severity, vs.HARD)

    def test_fallback_failure_reports_both_errors(self):
        doc = {"assets": {"d-hex": hex_asset(["_cng_fid", "h10", "h0"])}}
        f = vs.check_hex_row_uniqueness(doc, StubMCP(raise_exc=vs.MCPError("boom")))
        self.assertEqual([x.code for x in f], ["hex-row-uniqueness-check-failed"])
        self.assertIn("per-partition fallback", f[0].message)


class DataCheckFailureIsHard(unittest.TestCase):
    """A data-backed check that cannot run is UNVERIFIED, not clean. An escaping
    transport error (http.client.IncompleteRead on the long iucn-ranges queries)
    exited 1 with no [HARD] line, which the sweep harness recorded as CLEAN."""

    class ExplodingMCP:
        def query(self, sql):
            raise vs.MCPError("MCP transport failure: IncompleteRead: 0 bytes read")

    def _doc(self):
        return {"id": "x", "license": "CC-BY-4.0",
                "extent": {"temporal": {"interval": [["2020-01-01T00:00:00Z", None]]}},
                "links": [
                    {"rel": "self", "href": "https://s3-west.nrp-nautilus.io/public-x/stac-collection.json"},
                    {"rel": "root", "href": "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json"},
                    {"rel": "parent", "href": "https://s3-west.nrp-nautilus.io/public-data/stac/catalog.json"},
                ],
                "assets": {"x-hex": dict(hex_asset(["_cng_fid", "h10", "h0"]),
                                         **{"h3:native_resolution": 10,
                                            "h3:parent_resolutions": [0],
                                            "table:columns": [
                                                {"name": "_cng_fid", "type": "int64"},
                                                {"name": "h10", "type": "uint64"},
                                                {"name": "h0", "type": "int64"},
                                                {"name": "status", "type": "string",
                                                 "description": "Status code. Values: A=Active, I=Inactive",
                                                 "values": ["A", "I"]}]})}}

    def test_transport_failure_is_hard_not_silent(self):
        # End-to-end: every data-backed check refuses to score an asset it could not read,
        # so the run reports HARD rather than exiting 0 with advisories (which the sweep
        # would record as CLEAN).
        import json as _json, tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            _json.dump(self._doc(), fh)
        try:
            _, findings = vs.verify(path, do_data=True, do_recall=False,
                                    mcp=self.ExplodingMCP())
        finally:
            os.unlink(path)
        failed = [f for f in findings if f.code.endswith("check-failed")]
        self.assertTrue(failed, "a check that could not run must be reported")
        self.assertTrue(all(f.severity == vs.HARD for f in failed),
                        f"unverified must be HARD, got {[(f.code, f.severity) for f in failed]}")

    def test_post_wraps_transport_error_as_mcperror(self):
        import http.client
        c = vs.MCPClient()
        def boom(*a, **k):
            raise http.client.IncompleteRead(b"")
        orig = vs.urllib.request.urlopen
        vs.urllib.request.urlopen = boom
        try:
            with self.assertRaises(vs.MCPError):
                c._post({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        finally:
            vs.urllib.request.urlopen = orig



class LicenceDecidability(unittest.TestCase):
    """A placeholder licence (other/various/proprietary) names no terms, so it leaves
    redistribution decidable only if the licence link is itself a terms page or the
    description says what the terms are. Neither = ADVISORY (data-workflows#651).

    Advisory rather than hard on purpose: the verifier judges the URL by its text and
    cannot fetch the page, so this prompts human judgement instead of asserting a defect.
    Blocking would also fail collections like WDPA, whose link genuinely does state terms."""

    NRP = "https://s3-west.nrp-nautilus.io"

    def _doc(self, license_="other", href=None, desc=""):
        links = [
            {"rel": "self", "href": f"{self.NRP}/public-x/d/stac-collection.json"},
            {"rel": "root", "href": f"{self.NRP}/public-data/stac/catalog.json"},
            {"rel": "parent", "href": f"{self.NRP}/public-x/stac-collection.json"},
        ]
        if href:
            links.append({"rel": "license", "href": href})
        return {"type": "Collection", "id": "d", "license": license_,
                "description": desc, "links": links}

    def _codes(self, doc):
        return [f.code for f in vs.check_license(doc)]

    def test_download_form_link_with_silent_description_is_advisory(self):
        # bio-oracle: the link is a download form, the description never mentions terms.
        f = vs.check_license(self._doc(
            href="https://bio-oracle.org/downloads-to-email.php",
            desc="Global marine dissolved oxygen aggregated to H3 resolution 6."))
        self.assertEqual([x.code for x in f], ["license-terms-not-stated"])
        self.assertEqual(f[0].severity, vs.ADVISORY)

    def test_landing_page_link_is_advisory(self):
        # ebsa: a programme landing page states no terms.
        self.assertEqual(
            self._codes(self._doc(href="https://www.cbd.int/ebsa",
                                  desc="CBD-recognized marine areas.")),
            ["license-terms-not-stated"])

    def test_real_terms_page_link_is_silent(self):
        # wdpa: .../en/legal genuinely is the terms document. No boilerplate demanded.
        self.assertEqual(
            self._codes(self._doc("proprietary",
                                  "https://www.protectedplanet.net/en/legal")), [])

    def test_description_stating_terms_is_silent(self):
        # imma: link is a download page, but the description says what the terms are.
        self.assertEqual(
            self._codes(self._doc(
                href="https://example.org/imma-spatial-layer-download/",
                desc="Provided for non-commercial use; redistribution requires "
                     "written permission from the task force.")), [])

    def test_no_grant_located_wording_is_accepted(self):
        # The honest bio-oracle fix: say plainly that no grant was found.
        self.assertEqual(
            self._codes(self._doc(
                href="https://bio-oracle.org/downloads-to-email.php",
                desc="Upstream states 'all rights reserved' and publishes no licence; "
                     "no grant has been located.")), [])

    def test_missing_link_reports_once_not_twice(self):
        # The pre-existing HARD is the finding; the advisory must not pile on.
        f = vs.check_license(self._doc(href=None, desc="Nothing about terms."))
        self.assertEqual([x.code for x in f], ["license-link-missing"])

    def test_meta_collection_still_exempt(self):
        doc = self._doc(href=None, desc="")
        doc["links"].append({"rel": "child", "href": f"{self.NRP}/public-x/d/c/s.json"})
        self.assertEqual(self._codes(doc), [])

    def test_real_spdx_id_is_never_asked_for_prose(self):
        # A real SPDX id is decidable by itself.
        self.assertEqual(self._codes(self._doc("CC-BY-NC-4.0", desc="")), [])


class LicenceConsistencyAcrossCollections(unittest.TestCase):
    """One terms URL cannot grant two different things. wdpa ('proprietary') and
    wdoecm-may-2026 ('other') both cite protectedplanet.net/en/legal (#651)."""

    def _doc(self, cid, license_, href):
        return (cid, {"type": "Collection", "id": cid, "license": license_,
                      "links": [{"rel": "license", "href": href}]})

    def test_same_url_two_licences_flags_both(self):
        LEGAL = "https://www.protectedplanet.net/en/legal"
        out = vs.check_license_consistency([
            self._doc("wdpa", "proprietary", LEGAL),
            self._doc("wdoecm-may-2026", "other", LEGAL),
        ])
        self.assertEqual({cid for cid, _ in out}, {"wdpa", "wdoecm-may-2026"})
        self.assertTrue(all(f.severity == vs.ADVISORY for _, f in out))
        self.assertTrue(all(f.code == "license-inconsistent-for-terms" for _, f in out))

    def test_same_url_same_licence_is_silent(self):
        LEGAL = "https://www.protectedplanet.net/en/legal"
        self.assertEqual(vs.check_license_consistency([
            self._doc("wdpa", "proprietary", LEGAL),
            self._doc("wdoecm-may-2026", "proprietary", LEGAL),
        ]), [])

    def test_trailing_slash_and_case_do_not_split_a_url(self):
        out = vs.check_license_consistency([
            self._doc("a", "proprietary", "https://Example.org/Legal/"),
            self._doc("b", "other", "https://example.org/legal"),
        ])
        self.assertEqual({cid for cid, _ in out}, {"a", "b"})

    def test_different_urls_are_independent(self):
        self.assertEqual(vs.check_license_consistency([
            self._doc("a", "proprietary", "https://example.org/one"),
            self._doc("b", "other", "https://example.org/two"),
        ]), [])

    def test_catalog_is_skipped(self):
        docs = [("root", {"type": "Catalog", "id": "root", "license": "various",
                          "links": [{"rel": "license", "href": "https://example.org/x"}]}),
                self._doc("a", "other", "https://example.org/x")]
        self.assertEqual(vs.check_license_consistency(docs), [])

    def test_meta_collection_parent_is_exempt(self):
        # protected-planet ('other') is the parent of wdpa + wdoecm and cites the same
        # legal page. A parent's placeholder means "see the children", so it must not be
        # dragged in as a third voice — consistent with the licence-link exemption.
        LEGAL = "https://www.protectedplanet.net/en/legal"
        parent = ("protected-planet", {
            "type": "Collection", "id": "protected-planet", "license": "other",
            "links": [{"rel": "license", "href": LEGAL},
                      {"rel": "child", "href": "https://x/wdpa/stac-collection.json"}]})
        out = vs.check_license_consistency([
            parent,
            self._doc("wdpa", "proprietary", LEGAL),
            self._doc("wdoecm-may-2026", "other", LEGAL),
        ])
        self.assertEqual({cid for cid, _ in out}, {"wdpa", "wdoecm-may-2026"})


class TestStyles(unittest.TestCase):
    PM = {"href": "https://s3-west.nrp-nautilus.io/b/d.pmtiles",
          "type": "application/vnd.pmtiles", "vector:layers": ["d"], "roles": ["visual"]}

    def style(self, roles=("style",), **kw):
        a = {"href": "https://s3-west.nrp-nautilus.io/b/styles/d.json",
             "type": vs.STYLE_TYPE, "title": "D", "roles": list(roles)}
        a.update(kw)
        return a

    def codes(self, assets):
        return {(f.severity, f.code) for f in vs.check_styles({"assets": assets})}

    def test_pmtiles_without_style_is_advisory(self):
        self.assertEqual(self.codes({"d-pmtiles": self.PM}),
                         {(vs.ADVISORY, "pmtiles-no-style")})

    def test_single_style_needs_no_default(self):
        self.assertEqual(self.codes({"d-pmtiles": self.PM, "style-d": self.style()}), set())

    def test_several_styles_need_exactly_one_default(self):
        two = {"d-pmtiles": self.PM, "style-a": self.style(), "style-b": self.style()}
        self.assertIn((vs.HARD, "style-default-count"), self.codes(two))
        two["style-a"] = self.style(roles=("style", "default"))
        self.assertEqual(self.codes(two), set())

    def test_wrong_media_type_and_location(self):
        bad = self.style(type="application/json",
                         href="https://s3-west.nrp-nautilus.io/b/d-style.json")
        got = self.codes({"d-pmtiles": self.PM, "style-d": bad})
        self.assertIn((vs.HARD, "style-media-type"), got)
        self.assertIn((vs.HARD, "style-not-in-styles-dir"), got)

    def test_one_default_per_pmtiles_file(self):
        e = dict(self.PM, href="https://s3-west.nrp-nautilus.io/b/e.pmtiles")
        both = {"d-pmtiles": self.PM, "e-pmtiles": e,
                "style-d": self.style(roles=("style", "default")),
                "style-d-x": self.style(),
                "style-e-y": self.style(roles=("style", "default"))}
        self.assertEqual(self.codes(both), set())
        both["style-d-x"] = self.style(roles=("style", "default"))
        self.assertIn((vs.HARD, "style-default-count"), self.codes(both))

    def test_fallback_default_is_hard(self):
        got = self.codes({"d-pmtiles": self.PM,
                          "style-fallback-d": self.style(roles=("style", "default"))})
        self.assertIn((vs.HARD, "style-fallback-default"), got)


class TestThumbnail(unittest.TestCase):
    STYLE = {"href": "s.json", "roles": ["style", "default"]}

    def codes(self, assets, **extra):
        return {f.code: f.severity for f in vs.check_thumbnail(dict(assets=assets, **extra))}

    def test_missing_thumbnail_is_advisory_when_drawable(self):
        self.assertEqual(self.codes({"s": self.STYLE}), {"thumbnail-missing": vs.ADVISORY})
        self.assertEqual(self.codes({}, renders={"r": {"assets": ["c"]}}),
                         {"thumbnail-missing": vs.ADVISORY})

    def test_nothing_to_draw_needs_no_thumbnail(self):
        self.assertEqual(self.codes({"p": {"href": "d.parquet"}}), {})

    def test_thumbnail_type(self):
        ok = {"href": "thumbnail.png", "type": "image/png", "roles": ["thumbnail"]}
        self.assertEqual(self.codes({"s": self.STYLE, "thumbnail": ok}), {})
        bad = dict(ok, type="application/octet-stream")
        self.assertEqual(self.codes({"s": self.STYLE, "thumbnail": bad}),
                         {"thumbnail-type": vs.HARD})


class TestTree(unittest.TestCase):
    ME = "https://h/b/x/stac-collection.json"

    def doc(self, **kw):
        d = {"type": "Collection", "links": [{"rel": "self", "href": self.ME},
                                             {"rel": "parent", "href": "../stac-collection.json"}],
             "assets": {}}
        d.update(kw); return d

    def parent(self, *kids):
        return lambda u: {"links": [{"rel": "self", "href": u}] + [{"rel": "child", "href": k} for k in kids]}

    def codes(self, d, fetch):
        return {f.code: f.severity for f in vs.check_tree(d, fetch)}

    def test_consistent_leaf(self):
        self.assertEqual(self.codes(self.doc(), self.parent("./x/stac-collection.json")), {})

    def test_parent_not_listing_me(self):
        self.assertEqual(self.codes(self.doc(), self.parent("./y/stac-collection.json")),
                         {"tree-parent-mismatch": vs.HARD})

    def test_unreadable_parent_is_advisory(self):
        self.assertEqual(self.codes(self.doc(), lambda u: None), {"tree-parent-unreadable": vs.ADVISORY})

    def test_mixed_node(self):
        d = self.doc(assets={"d": {"href": "d.parquet"}, "r": {"href": "README.md"},
                             "s": {"href": "s.json", "roles": ["style"]}})
        d["links"].append({"rel": "child", "href": "./c/stac-collection.json"})
        self.assertEqual(self.codes(d, self.parent("./x/stac-collection.json")), {"tree-mixed-node": vs.HARD})

    def test_grouping_node_typed_collection(self):  # #957: public-datacenters, public-pesticides
        d = self.doc()
        d["links"].append({"rel": "child", "href": "./c/stac-collection.json"})
        self.assertEqual(self.codes(d, self.parent("./x/stac-collection.json")),
                         {"tree-inner-collection": vs.HARD})

    def test_grouping_catalog_passes(self):
        d = self.doc(type="Catalog")
        d["links"].append({"rel": "child", "href": "./c/stac-collection.json"})
        self.assertEqual(self.codes(d, self.parent("./x/stac-collection.json")), {})


class TestRenderRange(unittest.TestCase):
    """A continuous render's rescale should cover where the data is (#881)."""

    def codes(self, rescale, p2, p98, band=None, render=None):
        doc = {"links": [{"rel": "self", "href": "https://h/b/c/stac-collection.json"}],
               "assets": {"d-cog": {"href": "../d.tif", "raster:bands": [band or {}]}},
               "renders": {"d": {"assets": ["d-cog"], "colormap_name": "viridis",
                                 "rescale": [rescale], **(render or {})}}}
        seen = []

        def stats(href, nodata):
            seen.append(href)
            return {"percentile_2": p2, "percentile_98": p98}
        out = {f.code for f in vs.check_render_range(doc, stats=stats)}
        self.assertTrue(not seen or seen == ["https://h/b/d.tif"])
        return out

    def test_matching_range_passes(self):
        self.assertEqual(self.codes([0, 17], 0, 16.2), set())

    def test_range_far_too_wide(self):  # wrc-2 flame length
        self.assertEqual(self.codes([0, 862], 0, 16.2), {"render-rescale-off-data"})

    def test_top_clipped(self):
        self.assertEqual(self.codes([0, 50], 2, 60), {"render-rescale-off-data"})

    def test_bottom_clipped(self):
        self.assertEqual(self.codes([127, 360], 19, 351), {"render-rescale-off-data"})

    def test_percentiles_unscaled_before_comparing(self):
        self.assertEqual(self.codes([0, 17], 0, 1620, band={"scale": 0.01}), set())

    def test_cyclic_colormap_skipped(self):  # ww3 wind-wave direction: 0..360, data 51..127
        self.assertEqual(self.codes([0, 360], 51, 127, render={"colormap_name": "twilight"}), set())

    def test_classed_render_skipped(self):
        doc = {"assets": {"d-cog": {"href": "d.tif"}},
               "renders": {"d": {"assets": ["d-cog"], "colormap": {"1": "#fff"}, "rescale": [[0, 1]]}}}
        self.assertEqual(vs.check_render_range(doc, stats=lambda *a: 1 / 0), [])

    def test_unreadable_is_advisory(self):
        doc = {"assets": {"d-cog": {"href": "d.tif"}},
               "renders": {"d": {"assets": ["d-cog"], "colormap_name": "viridis", "rescale": [[0, 1]]}}}
        (f,) = vs.check_render_range(doc, stats=lambda *a: 1 / 0)
        self.assertEqual((f.severity, f.code), (vs.ADVISORY, "render-range-unchecked"))


class TestRenderUnits(unittest.TestCase):
    def codes(self, band, rescale):
        doc = {"assets": {"d-cog": {"raster:bands": [band]}},
               "renders": {"d": {"assets": ["d-cog"], "rescale": [rescale]}}}
        return {(f.severity, f.code) for f in vs.check_render_units(doc)}

    SCALED = {"data_type": "int16", "scale": 0.01, "offset": 0}

    def test_stored_units_on_a_scaled_band_is_hard(self):
        self.assertEqual(self.codes(self.SCALED, [-204, 3250]),
                         {(vs.HARD, "render-rescale-raw-units")})

    def test_real_units_pass(self):
        self.assertEqual(self.codes(self.SCALED, [-2, 32]), set())

    def test_far_outside_statistics_is_advisory(self):
        band = dict(self.SCALED, statistics={"minimum": -200, "maximum": 3500})
        self.assertEqual(self.codes(band, [-2, 32]), set())
        self.assertEqual(self.codes(band, [100, 300]),
                         {(vs.ADVISORY, "render-rescale-outside-statistics")})


class TestDefaultStylePaint(unittest.TestCase):
    def run_check(self, sty):
        doc = {"assets": {"style-d": {"href": "x", "roles": ["style", "default"]},
                          "style-d-other": {"href": "y", "roles": ["style"]}}}
        return {(f.severity, f.code) for f in vs.check_default_style_paint(doc, lambda h: sty)}

    def layer(self, color):
        return {"layers": [{"type": "fill", "paint": {"fill-color": color}}]}

    def test_constant_colour_is_hard(self):
        self.assertEqual(self.run_check(self.layer("#4a7bb7")),
                         {(vs.HARD, "style-single-colour-default")})

    def test_stated_reason_passes(self):
        sty = dict(self.layer("#4a7bb7"), metadata={"glen:single_colour_reason": "no attributes"})
        self.assertEqual(self.run_check(sty), set())

    def test_data_driven_colour_passes(self):
        self.assertEqual(self.run_check(self.layer(["match", ["get", "a"], "x", "#f00", "#ccc"])),
                         set())

    def test_data_driven_width_passes(self):
        sty = {"layers": [{"type": "line", "paint": {
            "line-color": "#1E88E5",
            "line-width": ["interpolate", ["linear"], ["get", "streamorde"], 1, 0.3, 7, 2.5]}}]}
        self.assertEqual(self.run_check(sty), set())

    def test_unreadable_style_is_advisory(self):
        self.assertEqual(self.run_check(None), {(vs.ADVISORY, "style-unreadable")})


# ---------------------------------------------------------------------------
# Portolan column shape (PORTO-FMT-046/048, glen#441): one dictionary on the collection
# ---------------------------------------------------------------------------

FLAT_HREF = "https://s3-west.nrp-nautilus.io/public-x/d.parquet"
TILES_HREF = "https://s3-west.nrp-nautilus.io/public-x/d.pmtiles"
SELF_HREF = "https://s3-west.nrp-nautilus.io/public-x/d/stac-collection.json"


def portolan_doc(hex_cols=("_cng_fid", "name", "h8", "h0"), flat_list=None, links=()):
    """Dictionary covers flat + hex; flat matches it except for h*, so both keep lists."""
    dictionary = [
        {"name": "_cng_fid", "type": "int64", "description": "feature id"},
        {"name": "name", "type": "string", "description": "site name"},
        {"name": "kind", "type": "string", "description": "site kind",
         "values": [{"value": "a", "description": "A"}]},
        {"name": "geometry", "type": "binary", "description": "WKB"},
        {"name": "h8", "type": "uint64", "description": "H3 res 8"},
        {"name": "h0", "type": "uint64", "description": "H3 res 0"},
    ]
    flat = {"href": FLAT_HREF, "type": PARQUET}
    if flat_list is not None:
        flat["table:columns"] = flat_list
    return {
        "id": "d", "description": "", "table:columns": dictionary,
        "links": [{"rel": "self", "href": SELF_HREF}, *links],
        "assets": {
            "d-parquet": flat,
            "d-hex": {"href": HEX_HREF, "type": PARQUET,
                      "table:columns": [{"name": c, "type": "uint64"} for c in hex_cols]},
        },
    }


class ResolveColumns(unittest.TestCase):
    def test_per_asset_shape_is_returned_unchanged(self):
        doc = {"assets": {"d-hex": hex_asset(["h8"])}}
        self.assertIs(vs.resolve_columns(doc), doc)

    def test_asset_without_list_inherits_the_dictionary(self):
        r = vs.resolve_columns(portolan_doc())
        names = [c["name"] for c in r["assets"]["d-parquet"]["table:columns"]]
        self.assertEqual(names, ["_cng_fid", "name", "kind", "geometry", "h8", "h0"])

    def test_kept_list_takes_descriptions_and_values_by_name(self):
        r = vs.resolve_columns(portolan_doc(hex_cols=("_cng_fid", "kind", "h8", "h0")))
        cols = {c["name"]: c for c in r["assets"]["d-hex"]["table:columns"]}
        self.assertEqual(cols["kind"]["description"], "site kind")
        self.assertEqual(cols["kind"]["values"][0]["value"], "a")
        self.assertEqual(cols["kind"]["type"], "uint64")  # the asset's own type wins

    def test_resolution_does_not_mutate_the_published_doc(self):
        doc = portolan_doc()
        vs.resolve_columns(doc)
        self.assertNotIn("table:columns", doc["assets"]["d-parquet"])


class ColumnsPlacement(unittest.TestCase):
    def codes(self, doc):
        return {f.code: f.severity for f in vs.check_table_columns_placement(doc)}

    def test_portolan_shape_is_clean(self):
        self.assertEqual(self.codes(portolan_doc()), {})

    def test_per_asset_shape_is_advisory(self):
        doc = {"assets": {"d-hex": hex_asset(["h8", "h0"])}}
        self.assertEqual(self.codes(doc), {"table-columns-per-asset": vs.ADVISORY})

    def test_parquet_with_no_columns_anywhere_is_hard(self):
        doc = {"assets": {"d-parquet": {"href": FLAT_HREF, "type": PARQUET}}}
        self.assertEqual(self.codes(doc), {"parquet-no-table-columns": vs.HARD})

    def test_asset_column_missing_from_dictionary_is_hard(self):
        c = self.codes(portolan_doc(hex_cols=("_cng_fid", "ghost", "h0")))
        self.assertEqual(c, {"column-not-in-dictionary": vs.HARD})

    def test_duplicate_dictionary_entry_is_hard(self):
        doc = portolan_doc()
        doc["table:columns"].append({"name": "name", "type": "string"})
        self.assertEqual(self.codes(doc), {"column-dictionary-duplicate": vs.HARD})

    def test_described_asset_list_is_advisory(self):
        doc = portolan_doc()
        doc["assets"]["d-hex"]["table:columns"][1]["description"] = "site name"
        self.assertEqual(self.codes(doc), {"asset-column-described": vs.ADVISORY})

    def test_list_identical_to_dictionary_is_advisory(self):
        doc = portolan_doc()
        doc["assets"]["d-parquet"]["table:columns"] = [
            {"name": c["name"], "type": c["type"]} for c in doc["table:columns"]]
        self.assertEqual(self.codes(doc), {"asset-columns-redundant": vs.ADVISORY})


class PortolanThroughTheOtherChecks(unittest.TestCase):
    def test_hex_inheriting_geometry_from_the_dictionary_is_hard(self):
        doc = portolan_doc()
        del doc["assets"]["d-hex"]["table:columns"]
        codes = [f.code for f in vs.check_parquet_columns_shape(vs.resolve_columns(doc))]
        self.assertEqual(codes, ["hex-has-geom-column"])

    def test_asset_text_disagreeing_with_dictionary_is_divergent(self):
        doc = portolan_doc()
        doc["assets"]["d-hex"]["table:columns"][1]["description"] = "another name"
        codes = [f.code for f in vs.check_column_description_consistency(doc)]
        self.assertEqual(codes, ["column-description-divergent"])

    def test_verify_runs_clean_on_the_portolan_shape(self):
        import json, os, tempfile
        doc = portolan_doc()
        doc.update({"license": "CC-BY-4.0", "extent": {"temporal": {"interval": [[None, None]]}}})
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as t:
            json.dump(doc, t)
        try:
            _, findings = vs.verify(t.name, do_data=False, do_recall=False)
        finally:
            os.unlink(t.name)
        codes = {f.code for f in findings}
        for gone in ("parquet-no-table-columns", "table-columns-collection-level",
                     "hex-has-geom-column", "column-not-in-dictionary"):
            self.assertNotIn(gone, codes)


class PmtilesLink(unittest.TestCase):
    def doc(self, links=(), asset=True):
        d = {"links": [{"rel": "self", "href": SELF_HREF}, *links], "assets": {}}
        if asset:
            d["assets"]["d-pmtiles"] = {"href": TILES_HREF, "type": "application/vnd.pmtiles"}
        return d

    def codes(self, doc):
        return {f.code: f.severity for f in vs.check_pmtiles_link(doc)}

    def test_missing_link_is_hard(self):
        self.assertEqual(self.codes(self.doc()), {"pmtiles-no-link": vs.HARD})

    def test_relative_link_matching_the_asset_is_clean(self):
        link = {"rel": "pmtiles", "href": "../d.pmtiles", "type": "application/vnd.pmtiles"}
        self.assertEqual(self.codes(self.doc([link])), {})

    def test_link_without_asset_is_hard(self):
        link = {"rel": "pmtiles", "href": TILES_HREF, "type": "application/vnd.pmtiles"}
        self.assertEqual(self.codes(self.doc([link], asset=False)),
                         {"pmtiles-link-without-asset": vs.HARD})

    def test_wrong_link_type_is_hard(self):
        link = {"rel": "pmtiles", "href": TILES_HREF, "type": "application/octet-stream"}
        self.assertEqual(self.codes(self.doc([link])), {"pmtiles-link-type": vs.HARD})


class TestCitation(unittest.TestCase):
    """Apps cite a dataset from sci:citation, sci:doi or a cite-as link (#822)."""

    def codes(self, **kw):
        return [(f.severity, f.code) for f in vs.check_citation({"links": [], **kw})]

    def test_nothing_is_advisory(self):
        self.assertEqual(self.codes(), [(vs.ADVISORY, "citation-missing")])

    def test_doi_without_text(self):
        self.assertEqual(self.codes(**{"sci:doi": "10.1/x"}), [(vs.ADVISORY, "citation-text-missing")])

    def test_cite_as_without_text(self):
        d = {"links": [{"rel": "cite-as", "href": "https://doi.org/10.1/x"}]}
        self.assertEqual([f.code for f in vs.check_citation(d)], ["citation-text-missing"])

    def test_citation_text_passes(self):
        self.assertEqual(self.codes(**{"sci:citation": "A. 2020. Data."}), [])


class TestPortolanMetadata(unittest.TestCase):
    SCHEMA = "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json"
    WML = "https://stac-extensions.github.io/web-map-links/v1.3.0/schema.json"
    MIRROR = [{"name": "US Census Bureau", "roles": ["producer", "licensor"]},
              {"name": "Boettiger Lab", "roles": ["host", "processor"]}]

    def clean(self, **over):
        d = {"type": "Collection", "stac_version": "1.1.0",
             "stac_extensions": [self.SCHEMA, self.WML], "providers": self.MIRROR,
             "updated": "2026-11-18T00:00:00Z",
             "links": [{"rel": "via", "href": "https://example.org/", "type": "text/html"},
                       {"rel": "describedby", "href": "./README.md", "type": "text/markdown"},
                       {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown"},
                       {"rel": "pmtiles", "href": "d.pmtiles", "type": "application/vnd.pmtiles"}],
             "assets": {
                 "d-pmtiles": {"href": "d.pmtiles", "type": "application/vnd.pmtiles",
                               "roles": ["visual"], "title": "T", "description": "D",
                               "file:size": 1, "file:checksum": "1220ab"},
                 "d-hex": {"href": "d/hex/h0=*/data_0.parquet", "roles": ["data"],
                           "title": "T", "description": "D"}}}
        d.update(over)
        return d

    def codes(self, doc):
        return {f.code: f.severity for f in vs.check_portolan_metadata(doc)}

    def test_compliant_collection_is_clean(self):
        self.assertEqual(self.codes(self.clean()), {})

    def test_every_gap_is_advisory(self):
        doc = self.clean(stac_version="1.0.0", stac_extensions=[], updated=None)
        doc["links"] = [l for l in doc["links"] if l["rel"] != "via"]
        a = doc["assets"]["d-pmtiles"]
        a["roles"] = ["data"]
        del a["description"], a["file:checksum"]
        self.assertEqual(self.codes(doc), {
            "portolan-stac-version": vs.ADVISORY, "portolan-schema-uri": vs.ADVISORY,
            "portolan-web-map-links": vs.ADVISORY, "portolan-pmtiles-visual": vs.ADVISORY,
            "portolan-via-link": vs.ADVISORY, "portolan-updated": vs.ADVISORY,
            "portolan-asset-text": vs.ADVISORY, "portolan-file-metadata": vs.ADVISORY})

    def test_glob_asset_needs_no_file_metadata(self):
        # the hex asset in clean() has a glob href and no file:* fields
        self.assertNotIn("portolan-file-metadata", self.codes(self.clean()))

    def test_via_and_updated_only_for_mirrors(self):
        own = [{"name": "Boettiger Lab", "roles": ["producer", "host"]}]
        doc = self.clean(providers=own, updated=None)
        doc["links"] = [l for l in doc["links"] if l["rel"] != "via"]
        self.assertEqual(self.codes(doc), {})
        # undecidable provenance (no host) is skipped, as rashid does
        self.assertEqual(self.codes(self.clean(providers=self.MIRROR[:1], updated=None)), {})

    def test_via_link_must_be_html(self):
        doc = self.clean()
        doc["links"][0]["type"] = "application/json"
        self.assertEqual(self.codes(doc), {"portolan-via-link": vs.ADVISORY})

    def test_catalog_gets_only_version_and_schema(self):
        self.assertEqual(self.codes({"type": "Catalog", "stac_version": "1.0.0", "links": []}),
                         {"portolan-stac-version": vs.ADVISORY,
                          "portolan-schema-uri": vs.ADVISORY,
                          "portolan-describedby-link": vs.ADVISORY,
                          "portolan-agents-link": vs.ADVISORY})

    def test_readme_and_agents_links(self):
        doc = self.clean()
        doc["links"] = [l for l in doc["links"] if l["rel"] not in ("describedby", "agents")]
        doc["links"].append({"rel": "describedby", "href": "https://example.org/meta.xml",
                             "type": "text/html"})
        self.assertEqual(self.codes(doc), {"portolan-describedby-link": vs.ADVISORY,
                                           "portolan-agents-link": vs.ADVISORY})


class TestPartitionStorage(unittest.TestCase):
    """#1025: an s3:// partition:glob names its NRP bucket in storage:schemes."""

    def doc(self, **over):
        d = {"type": "Collection",
             "stac_extensions": [vs.STORAGE_EXT],
             "partition:glob": "s3://public-x/d/hex/h0=*/data_0.parquet",
             "storage:schemes": {"nrp": {"type": "custom-s3", "platform": vs.NRP_ENDPOINT,
                                         "bucket": "public-x"}},
             "assets": {"d-hex": {"href": "https://s3-west.nrp-nautilus.io/public-x/d/hex/"
                                          "h0=*/data_0.parquet"}}}
        d.update(over)
        return d

    def codes(self, doc):
        return {f.code: f.severity for f in vs.check_partition_storage(doc)}

    def test_declared_glob_is_clean(self):
        self.assertEqual(self.codes(self.doc()), {})

    def test_no_glob_is_not_checked(self):
        doc = self.doc()
        del doc["partition:glob"], doc["storage:schemes"]
        doc["stac_extensions"] = []
        self.assertEqual(self.codes(doc), {})

    def test_undeclared_glob_fails(self):
        self.assertEqual(self.codes(self.doc(stac_extensions=[], **{"storage:schemes": {}})),
                         {"partition-storage-extension": vs.HARD,
                          "partition-storage-scheme": vs.HARD})

    def test_scheme_must_name_nrp_and_the_bucket(self):
        for entry in ({"type": "aws-s3", "platform": "https://s3.amazonaws.com", "bucket": "public-x"},
                      {"type": "custom-s3", "platform": vs.NRP_ENDPOINT, "bucket": "public-y"},
                      {"type": "custom-s3", "platform": "https://example.org", "bucket": "public-x"}):
            self.assertEqual(self.codes(self.doc(**{"storage:schemes": {"nrp": entry}})),
                             {"partition-storage-scheme": vs.HARD}, entry)

    def test_s3_hrefs_need_refs(self):
        doc = self.doc()
        doc["assets"]["d-parquet"] = {
            "href": "https://s3-west.nrp-nautilus.io/public-x/d.parquet",
            "alternate": {"s3": {"href": "s3://public-x/d.parquet"}}}
        self.assertEqual(self.codes(doc), {"partition-storage-refs": vs.HARD})
        doc["assets"]["d-parquet"]["alternate"]["s3"]["storage:refs"] = ["nrp"]
        self.assertEqual(self.codes(doc), {})


class PortolanLayout(unittest.TestCase):
    """A node is catalog.json / collection.json and its id is its folder path (#1060)."""

    N = "https://s3-west.nrp-nautilus.io"

    def codes(self, type_, id_, self_href):
        doc = {"type": type_, "id": id_, "links": [{"rel": "self", "href": self_href}]}
        return {f.code: f.severity for f in vs.check_portolan_layout(doc)}

    def test_path_ids(self):
        self.assertEqual(self.codes("Collection", "tpl/landvote",
                                    f"{self.N}/public-tpl/landvote/collection.json"), {})
        self.assertEqual(self.codes("Catalog", "tpl", f"{self.N}/public-tpl/catalog.json"), {})
        self.assertEqual(self.codes("Collection", "barred-owl",
                                    f"{self.N}/public-barred-owl/collection.json"), {})

    def test_short_id_refused(self):
        self.assertEqual(self.codes("Collection", "landvote",
                                    f"{self.N}/public-tpl/landvote/collection.json"),
                         {"portolan-path-id": vs.HARD})

    def test_old_filename_refused(self):
        self.assertEqual(self.codes("Collection", "landvote",
                                    f"{self.N}/public-tpl/landvote/stac-collection.json"),
                         {"portolan-filename": vs.HARD})
        self.assertEqual(self.codes("Catalog", "tpl", f"{self.N}/public-tpl/collection.json"),
                         {"portolan-filename": vs.HARD})

    def test_root_skipped(self):
        self.assertEqual(self.codes("Catalog", "boettiger-lab",
                                    f"{self.N}/public-data/stac/catalog.json"), {})

    def test_relative_structural_links_accepted(self):
        doc = {"links": [{"rel": "self", "href": f"{self.N}/public-tpl/landvote/collection.json"},
                         {"rel": "root", "href": f"{self.N}/public-data/stac/catalog.json"},
                         {"rel": "parent", "href": "../catalog.json"}]}
        self.assertEqual([f.code for f in vs.check_nav_links(doc)], [])
