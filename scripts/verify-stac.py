#!/usr/bin/env python3
"""
verify-stac.py — one verifier for the whole STAC-correctness check suite.

Promotes every written STAC rule in AGENTS.md from "an agent remembered it" to an
enforced gate. Runs three tiers of checks against a published STAC collection:

  HARD      — a real defect; exits non-zero. Blocks merge / publish.
  ADVISORY  — informational; printed but never affects exit code (keeps the gate
              precise — see the categorical recall gap below).

Static checks (no data; just the STAC JSON):
  - license present + a recognized SPDX id, or other/various/proprietary WITH a
    license link — EXCEPT a meta-collection (has child links) may use various/other
    with no link, since the licenses live on (and are gated per) its children
  - a placeholder license (other/various/proprietary) must leave redistribution
    DECIDABLE: the licence link is itself a terms page, or the description says what
    the terms are. Neither = ADVISORY (#651) — advisory because the verifier judges the
    URL by its text and cannot read the page
  - nav links: self/root/parent present + well-formed; child (if any) well-formed
  - extent.temporal.interval present, each endpoint RFC 3339 (or null for an open
    end), start not after end — pystac parses these eagerly, so a malformed value
    makes the whole collection unloadable for every MCP consumer
  - asset keys follow {last-segment}-{format}; no generic keys
  - no asset href points into a `raw/` prefix: raw/ holds upstream input staged for a
    rebuild, and the backup tier treats it as disposable (#721)
    (pmtiles/geoparquet/hex/parquet/cog/h3-parquet)
  - hex asset href uses the hive glob  …/hex/h0=*/data_0.parquet  (not a bare dir)
  - hex asset declares h3:native_resolution + h3:parent_resolutions (incl 0)
  - vector:layers on every PMTiles asset
  - Portolan styles (PORTO-CORE-069/070, PORTO-FMT-014/015): a style asset is typed
    application/vnd.mapbox.style+json under styles/; with several, exactly one carries
    the `default` role for each PMTiles file (glen matches a style to its file, glen#440).
    A file's default is a considered style on its primary variable: a one-colour
    `style-fallback-*` default is HARD, and so is a default whose colour is a constant
    unless the style says why in `glen:single_colour_reason` (scripts/default-style.py).
    ADVISORY: a PMTiles collection with no style asset (catalog-wide debt being
    retrofitted from the GLEN app configs, #881)
  - ADVISORY: a collection with no `sci:citation`, `sci:doi` or `cite-as` link
    (`citation-missing`), or a DOI with no `sci:citation` text (`citation-text-missing`);
    apps cite datasets from these fields (#822)
  - a render's `rescale` is in real units: a map app unscales a band that declares a scale or
    offset before TiTiler applies `rescale`. HARD when the range lies outside what the band's
    data type can hold after unscaling (a range in stored units); ADVISORY when it lies far
    outside the band's statistics, unscaled
  - table:columns in the Portolan shape (PORTO-FMT-046/048, glen#441): one column dictionary
    on the collection (name, type, description, values) covering every column of every
    data asset; an asset keeps its own list, names and types only, where its schema
    differs. An asset with no list of its own is described by the dictionary. The older
    per-asset shape is ADVISORY until the catalog is migrated. Every check below reads
    each asset's *effective* columns (resolve_columns). Geometry column included on the
    geoparquet asset, excluded on the hex asset
  - ADVISORY: a PMTiles collection with no collection-level `rel: pmtiles` link
    (PORTO-FMT-011); HARD: a pmtiles link with no matching PMTiles asset, since the
    deployed apps read the asset (FMT-013 allows both)
  - universal `_cng_fid` on vector assets (#369): HARD for a flat GeoParquet-with-
    geometry or a vector hex lacking it; raster-derived hex (no vector source in the
    collection) is exempt; a non-spatial table is ADVISORY (see the advisory list)
  - per-feature-duplication warning on aggregatable hex columns (area/length/
    count/amount/…)
  - categorical raster COG classification:classes completeness  [reuses lint-stac-categorical]
  - point datasets: a processing-resolution note in description/processing:notes
  - categorical column completeness (values + inline CODE=Name)  [reuses lint-stac-categorical]
  - PMTiles tile-accurate table:columns                          [reuses lint-stac-pmtiles-fields]
  - ADVISORY: Portolan metadata that is additive (#761, matched to rashid 0.4.0):
    stac_version 1.1.0, a Portolan schema URI, the web-map-links extension beside a
    `rel: pmtiles` link, the `visual` role on PMTiles, a title and description on every
    asset, file:size + file:checksum on every single-file asset, and on a mirror a
    `rel: via` text/html link and a top-level `updated`
  - ADVISORY: a title naming one US state whose bbox reaches well outside it, with no
    footprint sentence in the description — a set of whole units is not a state extent
    and a state-shaped title is what a consumer trusts instead of masking (#528)

Cross-collection check (needs the whole run, so it is not in STATIC_CHECKS):
  - one terms URL, one license value: collections citing the same licence href must
    agree on `license`. ADVISORY — it can see the disagreement but not which side is
    wrong, and it only fires when a run covers 2+ collections

Data-backed checks (delegated to the duckdb-geo MCP server, --no-data to skip):
  - every coded column's `values` array == the ingested DISTINCT set (automates the
    #114/#294 lesson; column-projected, never decodes the geometry chunk)
  - HARD: hex asset with an undocumented NULL finest-parent column (a coarser column
    is fully populated) — joining on it silently drops the largest features (#309 §2)
  - ADVISORY: polygon/point asset where a candidate feature-id column has rows ≫
    DISTINCT — possible per-feature row duplication (#309 §1; FP-prone, so advisory)
  - HARD: an inline hex-area formula in any column description / prose field — both the
    nominal-constant recipe (`… × cell_area_at_resolution_N`, a global average that ran
    the ca-30x30 CA extent ~6% low) and an inlined exact `h3_cell_area()` call; the
    area method belongs in the h3-guide, not baked into STAC where it goes stale (#389)
  - HARD: a column the STAC declares that is absent from every parquet file (stale STAC)
    or from only SOME files (heterogeneous/mixed-vintage build) — checked per file, not
    against the unioned glob schema which hides a partial hole (#534/#520); ADVISORY for a
    column present in the data but undocumented
  - HARD: a vector hex whose `_cng_fid` numbers features differently than its flat
    GeoParquet (#549). Presence (#369) and cardinality (#535) both pass when a hex
    merely renumbers features, but the id then points at a different feature per asset;
    caught by joining hex->flat on `_cng_fid` and asserting a shared attribute agrees.
  - HARD: a vector hex holding fewer features than its flat GeoParquet — a silently
    dropped feature (rfmo/rfb lost CCAMLR) that leaves schema + partitions intact and no
    other check sees (#535/#520); COUNT(DISTINCT _cng_fid) vs flat COUNT(*)

  - ADVISORY: a continuous render (`colormap_name` + `rescale`) whose range sits far from the
    COG's own 2nd–98th percentile (TiTiler `/cog/statistics`), so most pixels draw at one
    end of the ramp: wrc-2 flame length rescaled 0–862 over data at 0–16 (#881). Read from
    TiTiler, not the MCP, so it runs whenever data checks do

Advisory passes (never block):
  - recall: candidate string-categorical columns with a low DISTINCT count and no
    `values` array — catches the recall gap that missed PAD-US IUCN_Cat / Pub_Access
  - non-spatial parquet table with no `_cng_fid` — may be a feature fact table that
    should carry it, or a legit lookup/crosswalk/scores table (#369; human judgment)

Usage:
    scripts/verify-stac.py <collection-url-or-path> [...]
    scripts/verify-stac.py --bucket public-census --dataset census-2024/tract
    scripts/verify-stac.py --no-data <url>            # static + advisory only
    scripts/verify-stac.py --strict <url>             # promote chosen advisories to hard

Exit 0 = no HARD findings. Exit 1 = one or more HARD findings.

The heavy data check POSTs SQL to the geo-query MCP server
(https://geo-query.nrp-nautilus.io/mcp), so it is not bound by GitHub runner
resources or the slow public S3 endpoint. That route needs a bearer token in
MCP_AUTH_TOKEN; without one the server answers HTTP 401 and the run reports a HARD
`mcp-unavailable` (data checks that cannot run are not a pass). With --no-data the
same failure is only advisory, so the static pre-publish run needs no key. Set
MCP_ENDPOINT to use another server.
"""

import argparse
import collections
import copy
import tempfile
import importlib.util
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Severities & finding model
# ---------------------------------------------------------------------------

HARD = "HARD"
ADVISORY = "ADVISORY"


class Finding:
    __slots__ = ("severity", "code", "message")

    def __init__(self, severity: str, code: str, message: str):
        self.severity = severity
        self.code = code
        self.message = message

    def render(self, collection_id: str) -> str:
        tag = "ADVISORY" if self.severity == ADVISORY else "HARD"
        return f"[{tag}][{self.code}] [{collection_id}] {self.message}"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

NRP = "https://s3-west.nrp-nautilus.io"
SCRIPT_DIR = Path(__file__).resolve().parent


def load_doc(source: str) -> dict:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=60) as r:
            return json.load(r)
    return json.loads(Path(source).read_text())


# Buckets that hold pipeline infrastructure / the root catalog, never a dataset.
INFRA_BUCKETS = {"public-grids", "public-data", "public-output", "public-test",
                 "public-requests"}


def targets_from_yaml(text: str) -> set[tuple[str, str]]:
    """Extract (bucket, dataset) collection targets from a generated workflow YAML.

    The cng-datasets manifests reference each dataset by its S3 paths — e.g.
    s3://public-census/census-2024/tract.parquet, …/tract/hex, …/tract/chunks —
    which all collapse to the dataset 'census-2024/tract'. We never see the STAC URL
    in-repo (STAC lives only on S3), so the S3 path is the signal.
    """
    targets = set()
    for bucket, rest in re.findall(r"s3://(public-[a-z0-9-]+)/([^\s'\"]+)", text):
        if bucket in INFRA_BUCKETS:
            continue
        # A path inside a shell script can end in a line-continuation `\` or sit in
        # prose ("…/report.json)."). Neither character occurs in a dataset path.
        rest = rest.rstrip("\\,.;:)").strip("/")
        # Skip raw/staging inputs — never a dataset collection. `raw` may be a
        # top-level prefix (public-census/raw/…) OR nested under a domain prefix
        # (public-rivers/american-rivers/raw/<ds>-src.parquet, the staging layout
        # used when re-converting an existing GeoParquet), so exclude `raw` as ANY
        # path segment, not just the leading one.
        if not rest or "raw" in rest.split("/"):
            continue  # bucket-level / raw inputs aren't a dataset collection
        if re.search(r"\.(tif|tiff)$", rest, re.I):
            continue  # a COG raster (`<name>-cog.tif`, `…-cog-4326.tif`, …) is an asset
                      # of a collection, not a collection itself; the collection is
                      # derived from the dataset's hex/parquet path elsewhere in the YAML
        # cng-datasets 0.19+ also writes `<dataset>.checksums.json` and the hex plan
        # `<dataset>/_hex_plan.parquet`; both belong to the dataset's collection.
        rest = re.sub(r"\.checksums\.json$", "", rest)
        rest = re.sub(r"\.(parquet|pmtiles|gpkg|geojson)$", "", rest)
        for marker in ("/hex/", "/hex", "/chunks/", "/chunks", "/temp_versions", "/_hex_plan"):
            i = rest.find(marker)
            if i >= 0:
                rest = rest[:i]
                break
        rest = rest.strip("/")
        if rest and rest != "raw":
            targets.add((bucket, rest))
    return targets


def derive_url(bucket: str, dataset: str) -> str:
    """Collection URL from --bucket/--dataset, per the catalog's self-link convention:
    https://s3-west.nrp-nautilus.io/<bucket>/<dataset>/collection.json
    A dataset of '' (bucket-level collection) → …/<bucket>/collection.json (#1060).
    """
    bucket = bucket.strip("/")
    dataset = (dataset or "").strip("/")
    path = f"{bucket}/{dataset}" if dataset else bucket
    return f"{NRP}/{path}/collection.json"


def _collection_exists(url: str) -> bool:
    """True if a STAC doc loads at url (used to fall back to an enclosing collection)."""
    try:
        load_doc(url)
        return True
    except Exception:
        return False


def resolve_collection_url(bucket: str, dataset: str, exists=_collection_exists) -> str:
    """The collection that holds (bucket, dataset): the nearest one that exists.

    Many datasets share an enclosing collection rather than carrying their own:
    `public-ncp/invest-peru-2019/carbon-total` is an asset of
    `public-ncp/invest-peru-2019/collection.json`, and whole buckets such as
    public-carbon keep one collection at the root. So try the dataset, then each parent
    prefix, then the bucket root. Jumping straight to the bucket root skips the
    intermediate collection that actually holds the data (#903).

    If none exists (recipe not run yet at PR-open), keep the per-dataset URL so the
    load-error RED still fires, the intended pre-publish state.
    """
    parts = [p for p in dataset.strip("/").split("/") if p]
    for i in range(len(parts), -1, -1):
        url = derive_url(bucket, "/".join(parts[:i]))
        if exists(url):
            return url
    return derive_url(bucket, dataset)


# ---------------------------------------------------------------------------
# Reuse the two existing standalone linters (filenames have dashes → import by path)
# ---------------------------------------------------------------------------

def _load_sibling(modname: str, filename: str):
    path = SCRIPT_DIR / filename
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location(modname, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

_categorical = _load_sibling("lint_stac_categorical", "lint-stac-categorical.py")
_pmtiles = _load_sibling("lint_stac_pmtiles_fields", "lint-stac-pmtiles-fields.py")


# ---------------------------------------------------------------------------
# SPDX
# ---------------------------------------------------------------------------

# Curated set of SPDX ids that actually appear (or plausibly will) in this catalog,
# plus the sanctioned non-SPDX escape hatches. An id outside this set that still
# matches the SPDX shape is ADVISORY, not HARD — we don't want to block on an
# obscure-but-valid id we haven't enumerated.
KNOWN_SPDX = {
    "CC0-1.0", "CC-BY-1.0", "CC-BY-2.0", "CC-BY-2.5", "CC-BY-3.0", "CC-BY-4.0",
    "CC-BY-SA-3.0", "CC-BY-SA-4.0", "CC-BY-NC-3.0", "CC-BY-NC-4.0",
    "CC-BY-NC-SA-3.0", "CC-BY-NC-SA-4.0", "CC-BY-ND-4.0", "CC-BY-NC-ND-4.0",
    "CDLA-Permissive-1.0", "CDLA-Permissive-2.0", "CDLA-Sharing-1.0",
    "ODbL-1.0", "ODC-By-1.0", "PDDL-1.0",
    "Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "GPL-3.0-only",
    "GPL-1.0-or-later",  # an unversioned GPL grant: Bio-ORACLE (#886)
    "OGL-UK-3.0",
}
# Sanctioned non-SPDX values (AGENTS.md): escape hatches + US federal works.
NON_SPDX_OK = {"other", "various", "proprietary", "public-domain"}
# These REQUIRE an accompanying license link.
NEED_LICENSE_LINK = {"other", "various", "proprietary"}
SPDX_SHAPE = re.compile(r"^[A-Za-z0-9.+-]+$")

# What licence metadata has to deliver is DECIDABILITY: a reader must be able to work out
# whether we may redistribute, and under what restrictions. A real SPDX id delivers that by
# itself. A placeholder (other/various/proprietary) names no terms, so it delivers it only if
# something else does — the licence link, or the description (data-workflows#651).
#
# The verifier cannot fetch the linked page and read it, so it judges the URL text. Deliberately
# generous: this exists to keep a collection whose link genuinely IS a terms page quiet (WDPA's
# .../en/legal), not to certify that any page says anything.
TERMS_URL_RE = re.compile(
    r"(legal|licen[cs]|terms|rights|policy|government-works|creativecommons\.org"
    r"|opendatacommons|public[-_]?domain)", re.I)
# Vocabulary that marks a description as actually addressing the terms situation.
TERMS_TEXT_RE = re.compile(
    r"licen[cs]|terms of use|\bterms\b|redistribut|permission|copyright"
    r"|public domain|all rights reserved|no grant", re.I)

GENERIC_ASSET_KEYS = {"pmtiles", "geoparquet", "hex", "parquet", "cog", "h3-parquet", "h3"}

# Name tokens that mark a hex column as a per-feature magnitude — a value that is
# wrong to SUM across the duplicated (feature, cell) rows. Matched against *name*
# tokens only (never the description: e.g. PAD-US descriptions all contain
# "protected area", which would match everything), and only when the column type
# is numeric (a per-feature total is never a string/struct).
AGGREGATABLE_TOKENS = {
    "acre", "acres", "area", "areas", "length", "perimeter", "perim",
    "population", "pop", "count", "counts", "amount", "funding", "fund",
    "hectare", "hectares", "person", "persons", "dollar", "dollars", "cost",
    "mile", "miles", "sum", "total", "aland", "awater",
}
SAFE_HEX_COLS = {"h0", "h1", "h2", "h3", "h4", "h5", "h6", "h7", "h8", "h9",
                 "h10", "h11", "h12", "_cng_fid", "bbox"}
GEOM_COLS = {"geometry", "geom", "shape", "the_geom", "wkb_geometry"}  # compared lowercased
TIME_KEY_COLS = {"year", "month", "date", "epoch"}  # period keys, not feature attributes


def _is_numeric_type(t: str) -> bool:
    return t.lower().startswith(("int", "uint", "float", "double", "decimal", "number"))


def _name_tokens(name: str) -> set[str]:
    """Split a column name on underscores and camelCase boundaries; lowercase."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return {t.lower() for t in re.split(r"[_\W]+", spaced) if t}


def _is_geom_col(name: str) -> bool:
    return name.lower() in GEOM_COLS


def is_parquet(asset: dict) -> bool:
    return "parquet" in asset.get("type", "")


_H0_PARTITION = re.compile(r"/h0=\*/")


def is_hex_asset(key: str, asset: dict) -> bool:
    """A hive-partitioned H3 asset. The `h0=*` partition glob is the substantive signal:
    partition-dir names vary across the catalog (hex, hex-fractions, hex-max, hex-mean,
    hex-weights, taxonomy, p80-hex), and keying only off `/hex/` or a `-hex` key suffix
    silently skipped the h3-resolution / glob / hex-dup checks on every variant name and
    mis-flagged them as flat GeoParquet missing a geometry column."""
    href = asset.get("href", "")
    return ("/hex/" in href or key.endswith("-hex") or key == "hex"
            or bool(_H0_PARTITION.search(href)))


def is_pmtiles(asset: dict) -> bool:
    return "pmtiles" in asset.get("type", "")


def is_cog(asset: dict) -> bool:
    t = asset.get("type", "")
    return "tiff" in t or "geotiff" in t or bool(asset.get("raster:bands"))


# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------

def check_license(doc: dict) -> list[Finding]:
    out = []
    if doc.get("type") == "Catalog":
        return out  # a STAC Catalog is structural — it carries no license (only Collections do)
    lic = doc.get("license")
    links = doc.get("links", [])
    license_links = [l for l in links if l.get("rel") == "license"]
    has_license_link = bool(license_links)

    # A license link pointing at our OWN bucket means the terms document is one we
    # authored, not an upstream grant. Legitimate but rare: it is the only honest option
    # when a dataset was contributed directly and no terms were ever published (#579,
    # high-seas/mpa-candidates — a colleague's direct contribution: no citation, no
    # attribution, no URL). The rule below otherwise assumes a canonical upstream terms
    # page always exists somewhere, which for such data is unsatisfiable — `proprietary`
    # fails for the missing link, and inventing a terms URL is the guess AGENTS.md
    # forbids. Reported as ADVISORY so the special case stays visible in every audit
    # rather than being re-litigated, and so a self-authored note can never be mistaken
    # for verified upstream terms.
    # A copy of upstream terms published beside the data, next to a link to the publisher's own
    # page, is a mirror of an upstream grant rather than terms we wrote (rcn-national, #886:
    # TNC's Box share blocks downloads), so the advisory fires only when no upstream link exists.
    upstream = any(NRP not in (l.get("href") or "") for l in license_links)
    for l in license_links:
        if NRP in (l.get("href") or "") and not upstream:
            out.append(Finding(ADVISORY, "license-terms-self-hosted",
                                f"the {{'rel':'license'}} link points at our own bucket "
                                f"({l.get('href')}), so these are terms WE stated, not an "
                                f"upstream grant — correct only when the data was contributed "
                                f"directly with no published terms, and only if that document "
                                f"says so plainly."))

    if not lic:
        out.append(Finding(HARD, "license-missing",
                            "collection has no top-level `license` — set the upstream "
                            "SPDX id (or other/various/proprietary/public-domain)."))
        return out

    if lic in NON_SPDX_OK:
        # A meta-collection (one that has child links) may declare 'various' or
        # 'other' WITHOUT its own license link: the real licenses live on the
        # child collections — each verified individually — and downstream gating
        # (source.coop redistribution excludes, per-dataset decisions) keys on
        # those per-child licenses, not the parent. A single parent-level link
        # would be misleading for genuinely mixed children. 'proprietary' is NOT
        # exempted (it asserts specific restrictive terms, not "see children"),
        # and a LEAF collection (no children) still needs the link — that catches
        # the lazy-'various'-default case.
        is_meta = lic in {"various", "other"} and any(
            l.get("rel") == "child" for l in links)
        if lic in NEED_LICENSE_LINK and not is_meta:
            if not has_license_link:
                out.append(Finding(HARD, "license-link-missing",
                                    f"license is '{lic}' but there is no "
                                    f"{{'rel':'license'}} link to the canonical terms URL "
                                    f"(exempt only for a meta-collection with child links, "
                                    f"whose per-child licenses govern; this is a leaf)."))
                # The missing link IS the finding; do not also report that the terms
                # go unstated. One defect, one finding.
                return out

            # The link exists. Can a reader actually decide anything from this
            # collection? Either the link is itself a terms document, or the
            # description says what the situation is. Neither = undecidable.
            # ADVISORY, not HARD, on purpose: the verifier judges the URL by its text
            # and cannot read the page, so this is a prompt for human judgement rather
            # than a blocking claim. Blocking here would also fail collections whose
            # link genuinely does state the terms, for want of boilerplate.
            link_states_terms = any(
                TERMS_URL_RE.search(l.get("href") or "") for l in license_links)
            desc_states_terms = bool(TERMS_TEXT_RE.search(doc.get("description") or ""))
            if not link_states_terms and not desc_states_terms:
                hrefs = ", ".join(l.get("href") or "?" for l in license_links)
                out.append(Finding(ADVISORY, "license-terms-not-stated",
                                    f"license is '{lic}', which names no terms, and neither "
                                    f"the licence link ({hrefs}) nor the description states "
                                    f"what they are — so a reader cannot tell whether this may "
                                    f"be redistributed, or under what restrictions. Either use "
                                    f"the real SPDX id, link the actual terms page, or say "
                                    f"plainly in the description what is and is not granted "
                                    f"(including that no grant has been located, if so)."))
        return out

    if lic in KNOWN_SPDX:
        return out

    if SPDX_SHAPE.match(lic):
        out.append(Finding(ADVISORY, "license-unknown-spdx",
                            f"license '{lic}' is not in the verifier's known-SPDX set — "
                            f"confirm it is a valid SPDX identifier (verifier set is "
                            f"curated, not exhaustive)."))
    else:
        out.append(Finding(HARD, "license-invalid",
                            f"license '{lic}' is neither a recognized SPDX id nor one of "
                            f"{sorted(NON_SPDX_OK)} — do not guess; verify upstream terms."))
    return out


def check_nav_links(doc: dict) -> list[Finding]:
    out = []
    links = doc.get("links", [])
    by_rel = {}
    for l in links:
        by_rel.setdefault(l.get("rel"), []).append(l)

    # The root catalog (its `self` == its `root`) has no parent by definition.
    self_href = (by_rel.get("self") or [{}])[0].get("href", "")
    root_href = (by_rel.get("root") or [{}])[0].get("href", "")
    is_root = bool(self_href) and self_href == root_href

    for rel in ("self", "root", "parent"):
        if rel == "parent" and is_root:
            continue
        got = by_rel.get(rel)
        if not got:
            out.append(Finding(HARD, f"nav-{rel}-missing",
                                f"missing required navigation link rel='{rel}'."))
            continue
        href = got[0].get("href", "")
        # self is absolute; root and parent may be relative (Portolan, #1060), resolved
        # against self.
        if not href or (rel == "self" and not href.startswith(("http://", "https://"))):
            out.append(Finding(HARD, f"nav-{rel}-malformed",
                                f"rel='{rel}' link href is not an absolute URL: {href!r}."))

    # root should point at the canonical root catalog
    root = by_rel.get("root")
    if root and "public-data/stac/catalog.json" not in urllib.parse.urljoin(
            self_href, root[0].get("href", "")):
        out.append(Finding(ADVISORY, "nav-root-noncanonical",
                            f"rel='root' is {root[0].get('href')!r}; canonical root is "
                            f"{NRP}/public-data/stac/catalog.json."))

    # child is optional (leaf collections have none) but must be well-formed if present
    for c in by_rel.get("child", []):
        if not c.get("href", ""):
            out.append(Finding(HARD, "nav-child-malformed", "a rel='child' link has no href."))
        if c.get("rel") == "item":
            out.append(Finding(HARD, "nav-child-is-item",
                                "sub-collections must use rel='child', not 'item' "
                                "(item is for STAC Items/features)."))
    return out


# --- temporal extent: RFC 3339, or the collection is unloadable ------------
# STAC requires every `extent.temporal.interval` endpoint to be an RFC 3339
# date-time (or null for an open end). pystac parses these EAGERLY when it loads
# a collection, via dateutil.isoparse -- so a malformed endpoint is not a
# cosmetic defect, it makes the entire collection fail to load for every MCP
# consumer, silently. That is exactly how the seven BLM MLRS mineral collections
# went missing from the served catalog (mcp-data-server side: pystac raised
# "ValueError: Unused components in ISO string" and skipped the child).
#
# NOTE ON THE IMPLEMENTATION: do NOT reach for datetime.fromisoformat() here.
# On Python 3.11+ it is lenient enough to ACCEPT the very string that broke us --
# fromisoformat("1974-03-01T00:00:00.000000T00:00:00Z") returns a datetime rather
# than raising, so a fromisoformat-based gate would have passed these seven
# collections too. dateutil.isoparse (what the consumer actually uses) rejects
# it, but this verifier is deliberately stdlib-only -- CI runs it on a bare
# setup-python with no pip install step -- so match RFC 3339 explicitly instead.
# The pattern is stricter than either parser: it also requires a timezone
# designator and rejects a bare date, both of which STAC mandates.
RFC3339 = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


def check_temporal_extent(doc: dict) -> list[Finding]:
    out = []
    if doc.get("type") == "Catalog":
        return out  # a STAC Catalog has no spatial/temporal extent (only Collections do)
    extent = doc.get("extent")
    if not isinstance(extent, dict):
        return [Finding(HARD, "temporal-extent-missing",
                        "collection has no `extent` object.")]
    temporal = extent.get("temporal")
    if not isinstance(temporal, dict) or not isinstance(temporal.get("interval"), list) \
            or not temporal["interval"]:
        return [Finding(HARD, "temporal-extent-missing",
                        "collection has no `extent.temporal.interval` "
                        "(STAC requires one, with null for an open end).")]

    for pair in temporal["interval"]:
        if not isinstance(pair, list) or len(pair) != 2:
            out.append(Finding(HARD, "temporal-interval-malformed",
                                f"`extent.temporal.interval` entry is not a "
                                f"[start, end] pair: {pair!r}."))
            continue
        parsed = []
        for v in pair:
            if v is None:          # legitimate open start/end
                parsed.append(None)
                continue
            if not isinstance(v, str) or not RFC3339.match(v):
                out.append(Finding(HARD, "temporal-not-rfc3339",
                                    f"temporal extent endpoint {v!r} is not an "
                                    f"RFC 3339 date-time (expected e.g. "
                                    f"'1920-05-15T00:00:00Z'). pystac refuses to "
                                    f"load a collection with this value, so the "
                                    f"dataset disappears from the served catalog."))
                parsed.append(None)
                continue
            # Safe only because RFC3339 already gated the format above: compare as
            # real instants so a mixed 'Z' / '+05:00' pair can't compare backwards
            # the way a lexical string compare would.
            parsed.append(datetime.fromisoformat(v.replace("Z", "+00:00")))
        lo, hi = parsed
        if lo and hi and lo > hi:
            out.append(Finding(HARD, "temporal-interval-reversed",
                                f"temporal extent starts after it ends: "
                                f"{pair[0]} > {pair[1]}."))
    return out


def check_asset_keys(doc: dict) -> list[Finding]:
    out = []
    for key in doc.get("assets", {}):
        if key in GENERIC_ASSET_KEYS:
            out.append(Finding(HARD, "asset-key-generic",
                                f"asset key '{key}' is a generic format name — use "
                                f"'{{last-segment}}-{{format}}' (e.g. 'tract-{key}') so keys "
                                f"don't collide across collections."))
    return out


def check_asset_not_under_raw(doc: dict) -> list[Finding]:
    """An asset href must not point into a `raw/` prefix (#721). `raw/` holds upstream
    input staged so a build can restart, and the backup tier excludes it as re-downloadable.
    A published file there is not backed up, or costs that tier a per-bucket exemption.
    Publish a copy at a normal asset location instead, even when the file is upstream's own."""
    out = []
    for key, asset in doc.get("assets", {}).items():
        path = urllib.parse.urlparse(asset.get("href", "")).path
        if "raw" in path.split("/")[:-1]:
            out.append(Finding(HARD, "asset-under-raw",
                               f"asset '{key}' is published from a raw/ prefix ({asset['href']}). "
                               f"raw/ is upstream input staged for a rebuild and is not backed up; "
                               f"publish the file at a normal asset location."))
    return out


def check_hex_assets(doc: dict) -> list[Finding]:
    out = []
    for key, asset in doc.get("assets", {}).items():
        if not (is_parquet(asset) and is_hex_asset(key, asset)):
            continue
        href = asset.get("href", "")
        # hive glob, not a bare directory. Any partition-dir name is valid
        # (hex, hex-max, hex-mean, p80-hex, …) — the requirement is the
        # h0=* partition glob + a filename, which is what rejects a bare dir.
        if not re.search(r"/h0=\*/[^/]+\.parquet$", href):
            out.append(Finding(HARD, "hex-href-not-glob",
                                f"asset '{key}' hex href must be the hive glob "
                                f"…/h0=*/data_0.parquet (not a bare directory), got {href!r}."))
        # h3 resolutions declared
        native = asset.get("h3:native_resolution")
        parents = asset.get("h3:parent_resolutions")
        if native is None:
            out.append(Finding(HARD, "hex-no-native-res",
                                f"asset '{key}' missing 'h3:native_resolution'."))
        if parents is None:
            out.append(Finding(HARD, "hex-no-parent-res",
                                f"asset '{key}' missing 'h3:parent_resolutions'."))
        elif 0 not in parents:
            out.append(Finding(HARD, "hex-parent-res-no-0",
                                f"asset '{key}' h3:parent_resolutions {parents} must "
                                f"include 0 (the partition key)."))
    return out


def check_vector_layers(doc: dict) -> list[Finding]:
    out = []
    for key, asset in doc.get("assets", {}).items():
        if is_pmtiles(asset) and not asset.get("vector:layers"):
            out.append(Finding(HARD, "pmtiles-no-vector-layers",
                                f"PMTiles asset '{key}' missing 'vector:layers' "
                                f"(the MapLibre source-layer id)."))
    return out


STYLE_TYPE = "application/vnd.mapbox.style+json"


def check_styles(doc: dict) -> list[Finding]:
    """Portolan visualization styles (#881). Malformed style assets are HARD because they
    are new and cheap to get right; a missing style is ADVISORY until the retrofit
    (`scripts/app-styles.py`) has reached the whole catalog."""
    out = []
    assets = doc.get("assets", {})
    styles = {k: a for k, a in assets.items() if "style" in (a.get("roles") or [])}
    for key, a in styles.items():
        if a.get("type") != STYLE_TYPE:
            out.append(Finding(HARD, "style-media-type",
                               f"style asset '{key}' type is {a.get('type')!r}; "
                               f"Portolan requires {STYLE_TYPE!r} (PORTO-FMT-015)."))
        if "/styles/" not in a.get("href", ""):
            out.append(Finding(HARD, "style-not-in-styles-dir",
                               f"style asset '{key}' href should sit in a styles/ "
                               f"directory beside the data (PORTO-FMT-015)."))
        if not a.get("title"):
            out.append(Finding(HARD, "style-no-title",
                               f"style asset '{key}' needs a human-readable title."))
    defaults = [k for k, a in styles.items() if "default" in a.get("roles", [])]
    stems = sorted((k.removesuffix("-pmtiles") for k, a in assets.items() if is_pmtiles(a)),
                   key=len, reverse=True)
    if len(stems) > 1:  # one default per PMTiles file (glen#440)
        def stem_of(k):
            k = k.removeprefix("style-fallback-").removeprefix("style-")
            return next((s for s in stems if k == s or k.startswith(s + "-")), None)
        per = collections.Counter(stem_of(k) for k in defaults)
        for stem in sorted({stem_of(k) for k in styles} - {None}):
            if per[stem] != 1:
                out.append(Finding(HARD, "style-default-count",
                                   f"PMTiles file '{stem}-pmtiles' has {per[stem]} default "
                                   f"styles; exactly one must (PORTO-CORE-070, glen#440)."))
    elif len(styles) > 1 and len(defaults) != 1:
        out.append(Finding(HARD, "style-default-count",
                           f"{len(styles)} style assets and {len(defaults)} carry the "
                           f"'default' role; exactly one must (PORTO-CORE-070)."))
    for k in defaults:
        if k.startswith("style-fallback-"):
            out.append(Finding(HARD, "style-fallback-default",
                               f"default style '{k}' is a one-colour fallback. Build a default "
                               f"on the file's primary variable with scripts/default-style.py "
                               f"(skill stac-authoring, Step 5b)."))
    if not styles and any(is_pmtiles(a) for a in assets.values()):
        out.append(Finding(ADVISORY, "pmtiles-no-style",
                           "collection has PMTiles but no MapLibre style asset "
                           "(PORTO-CORE-069). Generate one with scripts/app-styles.py "
                           "or write one (skill stac-authoring)."))
    return out


def _fetch_style(href: str) -> dict | None:
    try:
        with urllib.request.urlopen(href, timeout=30) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001 — reported as a finding by the caller
        return None


def check_default_style_paint(doc: dict, fetch=_fetch_style) -> list[Finding]:
    """A default style must colour its features by a variable, unless the style records why
    the data has none worth showing (`glen:single_colour_reason`). Fetches each default."""
    out = []
    for key, a in doc.get("assets", {}).items():
        roles = a.get("roles") or []
        if "style" not in roles or "default" not in roles or key.startswith("style-fallback-"):
            continue
        sty = fetch(a.get("href", ""))
        if not isinstance(sty, dict):
            out.append(Finding(ADVISORY, "style-unreadable",
                               f"default style '{key}' could not be read from {a.get('href')}."))
            continue
        if (sty.get("metadata") or {}).get("glen:single_colour_reason"):
            continue
        # Data-driven if any colour, width, radius or opacity is an expression: a river network
        # in one colour with width by stream order shows its variable (NHDPlus flowlines, #914).
        layers = [l for l in sty.get("layers", []) if l.get("type") in ("fill", "line", "circle")]
        varying = [v for l in layers for k, v in (l.get("paint") or {}).items()
                   if k.split("-", 1)[-1] in ("color", "width", "radius", "opacity", "stroke-color")]
        if layers and not any(isinstance(v, list) for v in varying):
            out.append(Finding(HARD, "style-single-colour-default",
                               f"default style '{key}' draws every feature in one colour. Colour "
                               f"it by the file's primary variable (scripts/default-style.py), or, "
                               f"if the data has no variable worth showing, say why in the style's "
                               f"metadata `glen:single_colour_reason` (--single-colour REASON)."))
    return out


DTYPE_RANGE = {"int8": (-128, 127), "uint8": (0, 255), "int16": (-32768, 32767),
               "uint16": (0, 65535), "int32": (-2**31, 2**31 - 1), "uint32": (0, 2**32 - 1)}


def check_render_units(doc: dict) -> list[Finding]:
    """A render's rescale must be in the units a map app draws: real units once the band's
    scale and offset are applied (TiTiler unscales, then rescales)."""
    out = []
    assets = doc.get("assets", {})
    for rkey, r in (doc.get("renders") or {}).items():
        if not r.get("rescale"):
            continue
        for akey in r.get("assets", []):
            band = ((assets.get(akey) or {}).get("raster:bands") or [{}])[0]
            scale, offset = band.get("scale") or 1, band.get("offset") or 0

            def real(x):
                return x * scale + offset
            for lo, hi in r["rescale"][:1]:
                dt = DTYPE_RANGE.get(band.get("data_type"))
                if dt and (scale, offset) != (1, 0):
                    a, b = sorted(real(x) for x in dt)
                    if lo < a or hi > b:
                        out.append(Finding(HARD, "render-rescale-raw-units",
                                           f"render '{rkey}' rescales {lo}..{hi}, but asset '{akey}' "
                                           f"({band['data_type']}, scale {scale}, offset {offset}) "
                                           f"holds only {a:g}..{b:g} once unscaled: give the range "
                                           f"in real units."))
                        continue
                st = band.get("statistics") or {}
                if st.get("minimum") is not None and st.get("maximum") is not None:
                    a, b = sorted(real(st[k]) for k in ("minimum", "maximum"))
                    span = max(b - a, abs(b) * 1e-6, 1e-9)
                    if hi < a or lo > b or lo < a - span or hi > b + span:
                        out.append(Finding(ADVISORY, "render-rescale-outside-statistics",
                                           f"render '{rkey}' rescales {lo}..{hi}, far outside the "
                                           f"statistics of asset '{akey}' ({a:g}..{b:g} in real units)."))
    return out


TITILER = os.environ.get("TITILER_ENDPOINT", "https://titiler.nrp-nautilus.io")


def _titiler_stats(href: str, nodata=None) -> dict:
    """2nd/98th percentile of band 1, read from overviews (max_size 1024) by TiTiler."""
    q = {"url": href, "max_size": 1024, "p": [2, 98]}
    if nodata is not None:
        q["nodata"] = nodata
    url = f"{TITILER}/cog/statistics?" + urllib.parse.urlencode(q, doseq=True)
    with urllib.request.urlopen(url, timeout=180) as r:
        return next(iter(json.load(r).values()))


CYCLIC_COLORMAPS = {"twilight", "twilight_shifted", "hsv"}


def check_render_range(doc: dict, stats=_titiler_stats) -> list[Finding]:
    """A continuous render's rescale should cover where the data is (#881). Flags a range in
    which the 2nd–98th percentile fills under 30% of the ramp, or overshoots either end by
    more than 15%. Classed renders (`colormap`) are not stretched, and a cyclic colormap spans
    the whole circle by design (a direction in 0–360 whose data keeps to the trade winds), so
    both are skipped."""
    out = []
    base = next((l.get("href") for l in doc.get("links", []) if l.get("rel") == "self"), "")
    assets = doc.get("assets", {})
    for rkey, r in (doc.get("renders") or {}).items():
        if not r.get("rescale") or not r.get("colormap_name") or not r.get("assets"):
            continue
        if r["colormap_name"].removesuffix("_r") in CYCLIC_COLORMAPS:
            continue
        akey = r["assets"][0]
        a = assets.get(akey) or {}
        band = (a.get("raster:bands") or [{}])[0]
        scale, offset = band.get("scale") or 1, band.get("offset") or 0
        lo, hi = r["rescale"][0]
        try:
            st = stats(urllib.parse.urljoin(base, a.get("href", "")), r.get("nodata"))
            p2, p98 = (st[k] * scale + offset for k in ("percentile_2", "percentile_98"))
        except Exception as e:  # noqa: BLE001
            out.append(Finding(ADVISORY, "render-range-unchecked",
                               f"render '{rkey}': could not read statistics of asset '{akey}' "
                               f"from TiTiler ({e})."))
            continue
        if hi == lo:
            continue
        pa, pb = (p2 - lo) / (hi - lo), (p98 - lo) / (hi - lo)
        if pb - pa < 0.3 or pa < -0.15 or pb > 1.15:
            out.append(Finding(ADVISORY, "render-rescale-off-data",
                               f"render '{rkey}' rescales {lo:g}..{hi:g}, but 96% of asset "
                               f"'{akey}' lies in {p2:.4g}..{p98:.4g} (2nd–98th percentile, real "
                               f"units): most pixels draw at one end of the ramp. Rescale to "
                               f"about that range."))
    return out


COLUMN_FIELDS_FROM_DICTIONARY = ("description", "values")


def _carries_columns(asset: dict) -> bool:
    """Data assets that have a column schema: parquet (flat or hex) and PMTiles."""
    return is_parquet(asset) or is_pmtiles(asset)


def resolve_columns(doc: dict) -> dict:
    """The Portolan reading of `table:columns` (PORTO-FMT-046/048, glen#441).

    The collection carries one column dictionary. An asset with no list of its own is
    described by the whole dictionary; an asset that keeps a list (because its schema
    differs) takes `description` and `values` for each of its columns from the dictionary
    by name. Returns a copy in which every data asset carries its effective columns, so
    the checks written against per-asset lists keep working on either shape. A doc with
    no collection dictionary is returned unchanged (the older per-asset shape).
    """
    dictionary = {c.get("name"): c for c in doc.get("table:columns", []) or []
                  if isinstance(c, dict) and c.get("name")}
    if not dictionary:
        return doc
    out = copy.deepcopy(doc)
    for asset in out.get("assets", {}).values():
        if not _carries_columns(asset):
            continue
        own = asset.get("table:columns")
        if not own:
            asset["table:columns"] = copy.deepcopy(list(dictionary.values()))
            continue
        for col in own:
            entry = dictionary.get(col.get("name"))
            if not entry:
                continue
            for field in COLUMN_FIELDS_FROM_DICTIONARY:
                if field not in col and field in entry:
                    col[field] = copy.deepcopy(entry[field])
    return out


def check_table_columns_placement(doc: dict) -> list[Finding]:
    """Reads the doc AS PUBLISHED (not resolved): where the columns live is the point."""
    out = []
    dictionary = {c.get("name"): c for c in doc.get("table:columns", []) or []
                  if isinstance(c, dict) and c.get("name")}
    data_assets = {k: a for k, a in doc.get("assets", {}).items() if _carries_columns(a)}
    if not dictionary:
        if any(a.get("table:columns") for a in data_assets.values()):
            out.append(Finding(ADVISORY, "table-columns-per-asset",
                               "columns are described per asset; Portolan puts one column "
                               "dictionary on the collection (PORTO-FMT-046), with asset lists "
                               "only where an asset's schema differs (FMT-048). See skill "
                               "stac-authoring (glen#441)."))
        for key, asset in data_assets.items():
            if is_parquet(asset) and not asset.get("table:columns"):
                out.append(Finding(HARD, "parquet-no-table-columns",
                                   f"parquet asset '{key}' has no 'table:columns' and the "
                                   f"collection has no column dictionary."))
        return out

    names = [c.get("name") for c in doc.get("table:columns", []) if isinstance(c, dict)]
    dupes = sorted({n for n in names if n and names.count(n) > 1})
    if dupes:
        out.append(Finding(HARD, "column-dictionary-duplicate",
                           f"the collection's column dictionary lists {dupes} more than "
                           f"once; one entry per column name."))
    for key, asset in data_assets.items():
        own = asset.get("table:columns") or []
        missing = sorted({c.get("name") for c in own if c.get("name")} - set(dictionary))
        if missing:
            out.append(Finding(HARD, "column-not-in-dictionary",
                               f"asset '{key}' lists {missing}, which the collection's column "
                               f"dictionary does not; the dictionary must cover every column "
                               f"of every data asset, or their descriptions live nowhere."))
        described = sorted(c.get("name") for c in own
                           if c.get("name") in dictionary and c.get("description"))
        if described:
            out.append(Finding(ADVISORY, "asset-column-described",
                               f"asset '{key}' repeats descriptions for {described[:5]}"
                               f"{'…' if len(described) > 5 else ''}; descriptions belong in "
                               f"the collection's dictionary, the asset list keeps names and "
                               f"types only (PORTO-FMT-048)."))
        if own and [(c.get("name"), c.get("type")) for c in own] == \
                [(c.get("name"), c.get("type")) for c in doc["table:columns"]]:
            out.append(Finding(ADVISORY, "asset-columns-redundant",
                               f"asset '{key}' lists exactly the collection's columns; drop "
                               f"its list, an asset without one is described by the "
                               f"dictionary."))
    return out


def check_parquet_columns_shape(doc: dict) -> list[Finding]:
    """Geometry column present on flat GeoParquet, absent on hex (effective columns)."""
    out = []
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset):
            continue
        cols = asset.get("table:columns")
        if not cols:
            continue  # parquet-no-table-columns already reports it
        has_geom = any(_is_geom_col(c.get("name", "")) for c in cols)
        is_hex = is_hex_asset(key, asset)
        if is_hex and has_geom:
            out.append(Finding(HARD, "hex-has-geom-column",
                                f"hex asset '{key}' lists a geometry column in "
                                f"table:columns — hex parquet has no geometry; remove it "
                                f"(an asset with no list of its own inherits the collection's "
                                f"dictionary, geometry included, so give the hex its own list)."))
        if not is_hex and not has_geom:
            out.append(Finding(ADVISORY, "geoparquet-no-geom-column",
                                f"geoparquet asset '{key}' table:columns lists no geometry "
                                f"column ({sorted(GEOM_COLS)}); confirm it isn't a hex asset."))
    return out


def check_pmtiles_link(doc: dict) -> list[Finding]:
    """Portolan: PMTiles are reached through a collection-level `rel: pmtiles` link
    (PORTO-FMT-011, MUST). The PMTiles asset stays too (FMT-013 allows it): the deployed
    GLEN apps read the asset. A missing link is HARD: the catalog was backfilled (glen#441)."""
    out = []
    base = next((l.get("href") for l in doc.get("links", []) if l.get("rel") == "self"), "")
    absolute = lambda h: urllib.parse.urljoin(base, h or "")
    tiles = {absolute(a.get("href")) for a in doc.get("assets", {}).values() if is_pmtiles(a)}
    links = [l for l in doc.get("links", []) if l.get("rel") == "pmtiles"]
    if tiles and not links:
        out.append(Finding(HARD, "pmtiles-no-link",
                           "collection has a PMTiles asset but no `rel: pmtiles` link "
                           "(PORTO-FMT-011). Add one per PMTiles file, with type "
                           "application/vnd.pmtiles and pmtiles:layers; keep the asset."))
    for l in links:
        if l.get("type") != "application/vnd.pmtiles":
            out.append(Finding(HARD, "pmtiles-link-type",
                               f"pmtiles link '{l.get('href')}' must have type "
                               f"application/vnd.pmtiles."))
        if absolute(l.get("href")) not in tiles:
            out.append(Finding(HARD, "pmtiles-link-without-asset",
                               f"pmtiles link '{l.get('href')}' matches no PMTiles asset; keep "
                               f"the asset alongside the link, the deployed apps read it."))
    return out


def check_column_description_consistency(doc: dict) -> list[Finding]:
    """One text per column NAME per collection — the mcp-data-server#303 fold.

    `get_stac_details` folds per-column descriptions across every asset in the collection
    and **first-seen wins**, so a column documented two ways loses one version silently.
    That is not merely redundant text: whichever asset happens to be listed first decides
    what every consumer reads about that column on *all* assets.

    Two ways this bites, both observed on ca30x30-conserved-areas-terrestrial-2025
    (data-workflows#512):

      * A hex-only clause appended to a column that also exists on the flat GeoParquet
        ("…repeated on every hex cell — dedup by _cng_fid first") is dropped, because the
        flat is listed first. Eight duplication warnings were invisible this way. Such a
        note belongs in the hex asset's own `description`, which is always rendered.
      * A newly added asset that words a shared column differently loses to the older
        asset — and the older text may be *false* for the new asset. Here the surviving
        h10 text said "one row per (feature, h10) pair", true for the hex asset and wrong
        for the per-cell hex-weights assets.

    HARD as of data-workflows#532: the catalog-wide backlog (99 collections, 558 columns)
    was swept and reconciled, so a divergence is now a new regression to fix at creation, not
    inherited debt. It shipped ADVISORY in #512 only because the pre-gate cohort had not been
    swept yet (#509). Columns with no description (a lean PMTiles asset, per the PMTiles
    standard) are skipped — omitting text is not disagreeing about it.
    """
    out = []
    seen: dict[str, tuple[str, str]] = {}
    clashes: dict[str, set[str]] = {}
    sources = [("collection", doc.get("table:columns", []) or [])] + [
        (key, asset.get("table:columns", [])) for key, asset in doc.get("assets", {}).items()]
    for key, columns in sources:
        for col in columns:
            name, text = col.get("name", ""), col.get("description", "")
            if not name or not text:
                continue
            if name in seen and seen[name][1] != text:
                clashes.setdefault(name, {seen[name][0]}).add(key)
            seen.setdefault(name, (key, text))
    for name, assets in sorted(clashes.items()):
        winner = seen[name][0]
        out.append(Finding(HARD, "column-description-divergent",
            f"column '{name}' is documented differently on {sorted(assets)} — the #303 fold "
            f"keeps the first-seen text (from '{winner}') and silently drops the others. Use "
            f"one text everywhere; put asset-specific notes in that asset's `description`."))
    return out


def check_hex_dup_warning(doc: dict) -> list[Finding]:
    """Any aggregatable per-feature column on a hex asset must warn that it is repeated
    per (feature, cell) and give a dedup recipe."""
    out = []
    # Aggregation guidance may live at the hex ASSET-description level (or the
    # collection description) rather than per-column. That is in fact the location
    # the mcp-data-server renderer preserves: get_stac_details dedups per-column
    # descriptions across assets (mcp-data-server#303), so a per-column note on the
    # hex that differs from the flat's description is silently dropped from what the
    # LLM sees — while the per-asset `description` line is always rendered. So a note
    # on the hex asset (or collection) description satisfies this check. Per-column
    # notes are still accepted (legacy datasets) — this only ADDS the asset-level path.
    ASSET_NOTE = re.compile(
        r"repeated (on|for|across) (every|the)|never (use )?sum|do not sum|don't sum|"
        r"not safe to sum|per[- ]?feature|count\(distinct|select distinct|dedup|"
        r"deduplicat|multiply by .*cell area|sum is the .*total|area-weighted|reducer",
        re.I)
    coll_desc = doc.get("description", "") or ""
    for key, asset in doc.get("assets", {}).items():
        if not (is_parquet(asset) and is_hex_asset(key, asset)):
            continue
        # Asset-level (or collection-level) aggregation note → requirement satisfied
        # for the whole asset (this is what the renderer surfaces).
        if ASSET_NOTE.search(asset.get("description", "") or "") or ASSET_NOTE.search(coll_desc):
            continue
        for col in asset.get("table:columns", []):
            name = col.get("name", "")
            if name in SAFE_HEX_COLS or _is_geom_col(name):
                continue
            # Per-feature totals are numeric; a string/struct column is never one.
            if not _is_numeric_type(col.get("type", "")):
                continue
            if not (_name_tokens(name) & AGGREGATABLE_TOKENS):
                continue
            desc = col.get("description", "")
            warns = bool(re.search(
                r"repeated (on|for) every|never (use )?sum|do not sum|don't sum|"
                r"per[- ]?\(?feature|count\(distinct|row_number|select distinct|"
                r"deduplicat|dedup", desc, re.I))
            if not warns:
                out.append(Finding(HARD, "hex-dup-warning-missing",
                                    f"hex asset '{key}' column '{name}' looks like a "
                                    f"per-feature total but its description has no "
                                    f"duplication warning / dedup recipe (one hex row = one "
                                    f"(feature, cell) pair — SUM over hex double-counts)."))
    return out


def check_point_note(doc: dict) -> list[Finding]:
    """If this is a point dataset, it must document the processing resolution."""
    out = []
    gtype = (doc.get("properties", {}) or {}).get("geometry_type", "")
    text = " ".join([
        doc.get("description", ""),
        json.dumps(doc.get("properties", {}).get("processing:notes", "")),
        doc.get("properties", {}).get("processing:notes", "") if isinstance(
            doc.get("properties", {}).get("processing:notes"), str) else "",
    ]).lower()
    is_pointish = "point" in gtype.lower() or "point observation" in text or "each point" in text
    if not is_pointish:
        return out
    mentions_res = bool(re.search(r"h3 resolution\s*\d+|resolution\s*\d+|→\s*one h3|one h3 cell", text))
    if not mentions_res:
        out.append(Finding(ADVISORY, "point-no-resolution-note",
                            "looks like a point dataset but description/processing:notes "
                            "do not state the H3 processing resolution (each point → one "
                            "cell at res N)."))
    return out


# --- #389 — no inline hex-area formula in published STAC -------------------
# The area-from-hex recipe is generic guidance that lives in
# `mcp-data-server/h3-guide.md` (which the geo-agent reads). Any copy baked into a
# column description or prose field goes stale and becomes actively harmful:
#   * the NOMINAL-CONSTANT form (`… × cell_area_at_resolution_N`) is a global average
#     that undercounted the ca-30x30 California extent ~6% (mcp-data-server#294 / #389);
#   * even the EXACT `h3_cell_area(...)` form must not be inlined — a duplicated copy
#     drifts out of sync with the h3-guide (maintainer's final #389 resolution: the
#     recipe is REMOVED from STAC, not merely corrected).
# So the guard HARD-flags either formula anywhere in the doc. A hex column that is a
# per-feature total should just be flagged "repeated / never SUM on hex / dedup by
# <key>" and defer the area method to the h3-guide.
_AREA_FORMULA_PATTERNS = [
    ("area-recipe-nominal-constant", re.compile(r"cell_area_at_resolution", re.I),
     "the nominal per-resolution constant (a global average — undercounts real cell "
     "area by well over ±5% with latitude; ca-30x30 CA extent was ~6% low, #389)"),
    ("area-recipe-inlined", re.compile(r"h3_cell_area\s*\(", re.I),
     "an inline h3_cell_area() formula (even the exact recipe must not be baked into "
     "STAC — it drifts out of sync with the h3-guide; #389)"),
]


def _iter_strings(obj, path="$"):
    """Yield (json-path, string) for every string leaf in the STAC doc."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _iter_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _iter_strings(v, f"{path}[{i}]")


def check_inline_area_formula(doc: dict) -> list[Finding]:
    """HARD-flag any inline hex-area formula in a column description or prose field.

    The area-from-hex method is generic guidance sourced from the h3-guide; a copy in
    published STAC goes stale (see #389). Covers both the nominal-constant recipe and
    an inlined exact `h3_cell_area()` call, wherever they appear in the document.
    """
    out = []
    for path, text in _iter_strings(doc):
        for code, rx, why in _AREA_FORMULA_PATTERNS:
            if rx.search(text):
                out.append(Finding(HARD, code,
                                   f"inline hex-area formula at {path}: {why}. "
                                   f"Remove it — flag the column as a per-feature total "
                                   f"(repeated per hex cell, never SUM on hex, dedup by "
                                   f"key) and defer the area method to mcp-data-server/"
                                   f"h3-guide.md; do not inline the formula."))
    return out


# --- #528 — a title that names a state must not misstate the footprint ------
# The nhdplus-hr flowline collection was titled "(California)" and said "COVERAGE IS
# CALIFORNIA ONLY", because only the California HU4 units had been ingested. Both read
# as statements about the FOOTPRINT, which was 13 whole hydrologic units — 30.3% of its
# stream length lies in NV/UT/OR/AZ. A model trusted the title, skipped the California
# mask, and reported a headline number 8.5 points wrong (data-workflows#528; same
# mechanism as the pinyon-juniper defect, #505).
#
# The mechanical signal: the title names exactly one US state, but the declared bbox
# reaches well outside that state. ADVISORY, and suppressed once the description
# actually explains the footprint — the point is to prompt that sentence, not to ban
# region names in titles.
_STATE_BBOX = {  # (west, south, east, north), approximate — paired with a 1° tolerance
    "alabama": (-88.5, 30.2, -84.9, 35.0), "alaska": (-179.2, 51.2, 179.8, 71.4),
    "arizona": (-114.8, 31.3, -109.0, 37.0), "arkansas": (-94.6, 33.0, -89.6, 36.5),
    "california": (-124.5, 32.5, -114.1, 42.0), "colorado": (-109.1, 37.0, -102.0, 41.0),
    "connecticut": (-73.7, 40.9, -71.8, 42.1), "delaware": (-75.8, 38.4, -75.0, 39.8),
    "florida": (-87.6, 24.4, -80.0, 31.0), "georgia": (-85.6, 30.3, -80.8, 35.0),
    "hawaii": (-178.4, 18.9, -154.8, 28.4), "idaho": (-117.3, 42.0, -111.0, 49.0),
    "illinois": (-91.5, 36.9, -87.0, 42.5), "indiana": (-88.1, 37.8, -84.8, 41.8),
    "iowa": (-96.6, 40.4, -90.1, 43.5), "kansas": (-102.1, 37.0, -94.6, 40.0),
    "kentucky": (-89.6, 36.5, -81.9, 39.1), "louisiana": (-94.1, 28.9, -88.8, 33.0),
    "maine": (-71.1, 43.0, -66.9, 47.5), "maryland": (-79.5, 37.9, -75.0, 39.7),
    "massachusetts": (-73.5, 41.2, -69.9, 42.9), "michigan": (-90.4, 41.7, -82.1, 48.3),
    "minnesota": (-97.2, 43.5, -89.5, 49.4), "mississippi": (-91.7, 30.1, -88.1, 35.0),
    "missouri": (-95.8, 36.0, -89.1, 40.6), "montana": (-116.1, 44.4, -104.0, 49.0),
    "nebraska": (-104.1, 40.0, -95.3, 43.0), "nevada": (-120.0, 35.0, -114.0, 42.0),
    "new hampshire": (-72.6, 42.7, -70.6, 45.3), "new jersey": (-75.6, 38.9, -73.9, 41.4),
    "new mexico": (-109.1, 31.3, -103.0, 37.0), "new york": (-79.8, 40.5, -71.8, 45.0),
    "north carolina": (-84.3, 33.8, -75.5, 36.6), "north dakota": (-104.1, 45.9, -96.6, 49.0),
    "ohio": (-84.8, 38.4, -80.5, 42.0), "oklahoma": (-103.0, 33.6, -94.4, 37.0),
    "oregon": (-124.6, 41.9, -116.5, 46.3), "pennsylvania": (-80.5, 39.7, -74.7, 42.3),
    "rhode island": (-71.9, 41.1, -71.1, 42.0), "south carolina": (-83.4, 32.0, -78.5, 35.2),
    "south dakota": (-104.1, 42.5, -96.4, 46.0), "tennessee": (-90.3, 35.0, -81.6, 36.7),
    "texas": (-106.7, 25.8, -93.5, 36.5), "utah": (-114.1, 37.0, -109.0, 42.0),
    "vermont": (-73.5, 42.7, -71.5, 45.0), "virginia": (-83.7, 36.5, -75.2, 39.5),
    "washington": (-124.9, 45.5, -116.9, 49.0), "west virginia": (-82.7, 37.2, -77.7, 40.6),
    "wisconsin": (-92.9, 42.5, -86.8, 47.1), "wyoming": (-111.1, 41.0, -104.0, 45.0),
}
_FOOTPRINT_TOLERANCE_DEG = 1.0
# Phrases that contain a state name but do not name that state — "Sierra Nevada" is a
# California mountain range, "Washington, D.C." is not Washington state.
_NOT_A_STATE = re.compile(r"sierra nevada|washington,?\s*d\.?c\.?|kansas city", re.I)
# Prose that shows the footprint is already explained — the collection has done the work.
_FOOTPRINT_EXPLAINED = re.compile(
    r"not clipped|no[nt]e is clipped|whole (hydrologic|watershed|hu4|unit|basin)|"
    r"extends? (past|beyond|outside)|outside (the state|california|nevada|oregon)|"
    r"footprint:", re.I)


def check_region_title_vs_bbox(doc: dict) -> list[Finding]:
    """ADVISORY when a title names one US state but the bbox reaches well outside it.

    A collection ingested as whole administrative/hydrologic units is not a state
    extent, and a title that says otherwise is what a consumer (human or model) trusts
    instead of applying the mask (#528). Silent once the description states the real
    footprint.
    """
    title = _NOT_A_STATE.sub(" ", doc.get("title", "") or "")
    named = [s for s in _STATE_BBOX if re.search(rf"\b{re.escape(s)}\b", title, re.I)]
    # "West Virginia" also matches "virginia"; the longest name is the one being claimed.
    named = [s for s in named if not any(s != o and s in o for o in named)]
    if len(named) != 1:
        return []          # zero states named, or a multi-state title that isn't a claim
    state = named[0]
    try:
        west, south, east, north = doc["extent"]["spatial"]["bbox"][0][:4]
    except (KeyError, IndexError, TypeError, ValueError):
        return []
    sw, ss, se, sn = _STATE_BBOX[state]
    t = _FOOTPRINT_TOLERANCE_DEG
    over = [f"{d} by {v:.1f}°" for d, v in (
        ("west", sw - west), ("south", ss - south), ("east", east - se), ("north", north - sn))
        if v > t]
    if not over:
        return []
    if _FOOTPRINT_EXPLAINED.search(doc.get("description", "") or ""):
        return []
    return [Finding(ADVISORY, "title-names-state-but-bbox-exceeds-it",
                    f"title names '{state.title()}' but the declared bbox reaches outside "
                    f"it ({', '.join(over)}). If this was ingested as whole units that "
                    f"cross the state line, say so in the description — state the real "
                    f"footprint, how much lies outside, and the mask a state-level "
                    f"statistic needs. A unit set is not a state extent (#528).")]


def _asset_has_geom(asset: dict) -> bool:
    return any(_is_geom_col(c.get("name", "")) for c in asset.get("table:columns", []))


def _is_hex_like(key: str, asset: dict) -> bool:
    """A hive-partitioned H3 reduction. `is_hex_asset` only matches the …/hex/ path or a
    `-hex` key suffix; broaden here to ANY `h0=*` partition glob so raster reductions
    published under a variant partition dir — …/hex-max/h0=*/, …/hex-fractions/h0=*/,
    …/taxonomy/h0=*/ (plant-richness, cwhr13, gbif) — are recognised as hexes (hence
    exempted for a raster collection) rather than mistaken for flat non-spatial tables.
    A single-file `…-index.parquet` with only an h0 column is NOT partitioned, so it
    stays a table (correctly advisory)."""
    return is_hex_asset(key, asset) or bool(_H0_PARTITION.search(asset.get("href", "")))


def _collection_has_vector_source(doc: dict) -> bool:
    """True if the collection carries a geometry-bearing feature source — a flat
    GeoParquet with a geometry column, or a PMTiles asset. This (not COG-presence) is
    the robust signal for a *vector* collection: a raster reduce to H3 has neither, even
    when it ships no COG in the same collection (the richness / cwhr / gbif hexes)."""
    for key, asset in doc.get("assets", {}).items():
        if is_pmtiles(asset):
            return True
        if is_parquet(asset) and not is_hex_asset(key, asset) and _asset_has_geom(asset):
            return True
    return False


def _flat_vector_attrs(doc: dict) -> set[str]:
    """Lowercased attribute names documented on the collection's flat vector asset(s),
    excluding H3 indexes, bbox and geometry."""
    out = set()
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset) or is_hex_asset(key, asset):
            continue
        if not _asset_has_geom(asset):
            continue
        for col in asset.get("table:columns", []):
            name = col.get("name", "").lower()
            if name in SAFE_HEX_COLS or _is_geom_col(name):
                continue
            out.add(name)
    return out


def _is_percell_aggregation(doc: dict, asset: dict) -> bool:
    """True for a hex asset that is a per-CELL aggregation — one row per cell — derived
    from the collection's own features, rather than a per-(feature, cell) conversion.

    A cng-datasets vector hex always carries the source feature attributes forward, so it
    necessarily shares attribute names with the flat GeoParquet. A derived aggregation
    shares NONE: every non-index column is newly computed (data-workflows#506
    `…-hex-weights`: h-indexes + w1…w4 + n_units). Such an asset has collapsed the
    feature dimension away, so there is no per-feature identity left to carry and
    `_cng_fid` is as meaningless on it as on a raster reduce — where a row-unique id would
    in fact be actively misleading, since `COUNT(DISTINCT _cng_fid)` would then equal the
    cell count rather than a feature count.

    Deliberately a positive schema test rather than an opt-out flag: a genuine
    `_cng_fid`-missing defect still carries its source attributes and so still HARD-fails.

    A time key (`year`, …) shared with the flat asset does not count as a carried-over
    feature attribute: a per-(time, cell) aggregation of a multi-year vector legitimately
    keeps it (data-workflows#443 GMW `extent/hex`: year + mangrove_km2 + fraction).
    """
    flat = _flat_vector_attrs(doc) - TIME_KEY_COLS
    if not flat:
        return False
    attrs = {c.get("name", "").lower() for c in asset.get("table:columns", [])}
    attrs = {c for c in attrs
             if c not in SAFE_HEX_COLS and c not in TIME_KEY_COLS and not _is_geom_col(c)}
    return bool(attrs) and not (attrs & flat)


def _is_hex_derived_source(doc: dict, asset: dict) -> bool:
    """True for a per-cell hex that is the SOURCE of the collection's vector assets, not a
    conversion of them (data-workflows#774 `meow-coastal-band`: the h8 hex is the product;
    its GeoParquet/PMTiles are polygons dissolved FROM it, one per ecoregion x side x
    distance class).

    A cng-datasets vector hex carries every flat attribute forward (hex attrs >= flat
    attrs). So when EVERY geometry-bearing vector asset in the collection (flat GeoParquet
    with a geometry column, or PMTiles) documents `_cng_fid` itself and also has at least
    one attribute the hex lacks, the hex cannot be a conversion of any of them, and
    `_cng_fid` has no feature to identify on it. Positive schema test, as tight as
    `_is_percell_aggregation`: a genuine conversion hex missing `_cng_fid` still carries
    all of its flat's attributes and so still HARD-fails, and a vector asset that lacks
    `_cng_fid` itself never grants the exemption. (An under-documented hex is caught
    separately by the declared-schema-vs-data check.)
    """
    def attrs(cols):
        return {c.get("name", "").lower() for c in cols} - SAFE_HEX_COLS - TIME_KEY_COLS

    hex_attrs = {a for a in attrs(asset.get("table:columns", [])) if not _is_geom_col(a)}
    sources = []
    for key, a in doc.get("assets", {}).items():
        if is_pmtiles(a) or (is_parquet(a) and not _is_hex_like(key, a) and _asset_has_geom(a)):
            sources.append(a)
    if not sources:
        return False
    for a in sources:
        cols = a.get("table:columns", [])
        if "_cng_fid" not in {c.get("name", "").lower() for c in cols}:
            return False
        src_attrs = {x for x in attrs(cols) if not _is_geom_col(x)}
        if not (src_attrs - hex_attrs):
            return False
    return True


def check_cng_fid(doc: dict) -> list[Finding]:
    """Enforce the universal `_cng_fid` contract (#369).

    cng-datasets `convert_to_parquet` synthesizes `_cng_fid` on every conversion —
    always, additive, row-unique — so it is meant to be present on *every* vector
    parquet asset, flat GeoParquet and hex alike. A single uniform key then works for
    dedup / COUNT(DISTINCT) across all datasets, instead of per-dataset id discovery
    (the over-count failures behind #309 / open-llm-proxy#68). Source ids (`ramsarid`,
    `tpl_id`, `GEOID`) may accompany `_cng_fid` for cross-collection joins, but they do
    not replace it.

    The catalog holds three kinds of `_cng_fid`-free parquet, only one of which is a
    defect, so the severity is scoped to the issue's exact wording — a *vector asset
    (polygon/point/line, flat or hex)*:

      HARD — a vector feature conversion that is missing its id:
        - flat GeoParquet WITH a geometry column, or
        - a vector hex (a hex asset in a collection that has a geometry-bearing / PMTiles
          source). This is a `convert_to_parquet` product; `_cng_fid` must be there.

      exempt (silent) — raster-derived hex: a raster reduce into H3, not a feature
        conversion, so it correctly has no per-feature id. Detected as a hex asset whose
        collection has NO vector source (COG-independent — covers carbon/ghs-pop which
        ship a COG *and* richness/cwhr/gbif which do not).

      exempt (silent) — per-cell aggregation of a VECTOR collection's own features
        (#506 `…-hex-weights`): one row per cell, not per (feature, cell). The feature
        dimension is aggregated away, so `_cng_fid` has nothing to identify. Detected by
        `_is_percell_aggregation`: it shares no attribute column with the collection's
        flat GeoParquet, whereas a real conversion always carries its source attributes.

      exempt (silent) — a per-cell hex that is the SOURCE of the collection's vector
        assets (#774 `meow-coastal-band`): every flat GeoParquet / PMTiles carries its own
        `_cng_fid` plus attributes the hex lacks, so the hex is not a conversion of them.
        Detected by `_is_hex_derived_source`.

      ADVISORY — a non-spatial parquet table (no geometry, not a vector hex): could be a
        fact table that SHOULD carry `_cng_fid` (tpl `…-funding`, keyed by tpl_id) or a
        legitimate lookup / crosswalk / coefficient / long-form scores table that never
        went through `convert_to_parquet` (nci `predicts-crosswalk`, barred-owl `scores`,
        `taxa-list`). Only a human can tell those apart, so surface it — don't block CI.

    Non-parquet assets (COG, PMTiles, readme) are never checked. Assets with no
    `table:columns` are skipped — `parquet-no-table-columns` already HARD-flags those.

    Schema-level check on the asset's documented `table:columns` (which must mirror the
    real schema); the named offenders omit `_cng_fid` there because the data lacks it.
    """
    out = []
    has_vector_source = _collection_has_vector_source(doc)
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset):
            continue
        cols = asset.get("table:columns", [])
        if not cols:
            continue  # parquet-no-table-columns already HARD-flags a missing schema
        if "_cng_fid" in {c.get("name", "").lower() for c in cols}:
            continue
        hex_ = _is_hex_like(key, asset)
        common = ("cng-datasets synthesizes '_cng_fid' as the universal per-feature id "
                  "on every vector asset (flat + hex); reprocess through cng-datasets so "
                  "one key works for dedup / COUNT(DISTINCT) across datasets. A source id "
                  "(ramsarid, tpl_id, GEOID) may accompany _cng_fid but does not replace it.")
        if hex_:
            if not has_vector_source:
                continue  # raster-derived hex → no per-feature id by design
            if _is_percell_aggregation(doc, asset):
                continue  # per-cell aggregation → feature dimension collapsed by design
            if _is_hex_derived_source(doc, asset):
                continue  # the hex is the source; the vector assets are derived from it (#774)
            out.append(Finding(HARD, "cng-fid-missing",
                f"vector hex asset '{key}' does not document '_cng_fid'. " + common))
        elif _asset_has_geom(asset):
            out.append(Finding(HARD, "cng-fid-missing",
                f"vector flat GeoParquet asset '{key}' does not document '_cng_fid'. "
                + common))
        else:
            out.append(Finding(ADVISORY, "cng-fid-missing-nonspatial",
                f"non-spatial parquet asset '{key}' has no '_cng_fid'. If it is a feature "
                f"fact table (e.g. per-record funding keyed to a site), it should carry "
                f"_cng_fid — reprocess through cng-datasets. If it is a lookup / crosswalk "
                f"/ coefficient / long-form table, this is expected; leave it."))
    return out


def run_sibling_linter(mod, doc_source: str, code: str) -> list[Finding]:
    """Wrap an existing linter's `lint()` (returns list[str]) as HARD findings."""
    if mod is None:
        return [Finding(ADVISORY, f"{code}-unavailable",
                        f"sibling linter for '{code}' not found next to verify-stac.py.")]
    try:
        errs = mod.lint(doc_source)
    except Exception as e:  # never let a linter crash abort the whole verify
        return [Finding(ADVISORY, f"{code}-error", f"sibling linter '{code}' raised: {e}")]
    # The sibling linters prefix each message with "[collection_id] " — strip it so
    # render() doesn't print the id twice.
    return [Finding(HARD, code, re.sub(r"^\[[^\]]+\]\s*", "", e)) for e in errs]


def check_license_consistency(docs: list[tuple[str, dict]]) -> list[tuple[str, Finding]]:
    """Cross-collection: one terms URL must yield one `license` value.

    Two collections citing the SAME terms page cannot correctly declare different licences —
    the terms are the terms. `wdpa` ('proprietary') and `wdoecm-may-2026` ('other') both cite
    protectedplanet.net/en/legal, same publisher, same page, two answers (data-workflows#651).

    ADVISORY, and deliberately so. The verifier can see that two collections disagree but not
    which one is right, so it cannot direct a fix. It also only fires when two collections
    share a single invocation, which in CI depends on how many changed YAMLs happened to
    resolve to collections — a HARD would make the outcome depend on batching rather than on
    the catalog. Its real home is the catalog-wide sweep.

    Returns (collection_id, Finding) pairs so the caller can attribute each one.
    """
    by_href: dict[str, dict[str, list[str]]] = {}
    for cid, doc in docs:
        if doc.get("type") == "Catalog":
            continue
        lic = doc.get("license")
        if not lic:
            continue
        # Meta-collections are exempt, as they already are from the licence-link rule:
        # a parent's placeholder means "see the children", not a claim about the terms
        # page it happens to cite. `protected-planet` ('other') sits above wdpa and
        # wdoecm and would otherwise be dragged into their disagreement as a third voice.
        if any(l.get("rel") == "child" for l in doc.get("links", [])):
            continue
        for l in doc.get("links", []):
            if l.get("rel") != "license":
                continue
            href = (l.get("href") or "").strip().rstrip("/").lower()
            if not href:
                continue
            by_href.setdefault(href, {}).setdefault(lic, []).append(cid)

    out: list[tuple[str, Finding]] = []
    for href, lics in sorted(by_href.items()):
        if len(lics) < 2:
            continue
        summary = "; ".join(
            f"'{lic}' ({', '.join(sorted(set(cids)))})" for lic, cids in sorted(lics.items()))
        for lic, cids in sorted(lics.items()):
            for cid in sorted(set(cids)):
                out.append((cid, Finding(
                    ADVISORY, "license-inconsistent-for-terms",
                    f"this collection declares license '{lic}', but {href} is cited by "
                    f"collections declaring different licenses: {summary}. One terms page "
                    f"cannot grant two different things — reconcile them.")))
    return out


NON_DATA_ROLES = {"style", "thumbnail", "metadata", "overview"}


def check_tree(doc: dict, fetch=_fetch_style) -> list[Finding]:
    """Nested catalogs, flat collections (#762, PORTO-CORE-004/014/018): a node with children
    holds no data assets itself and is typed Catalog, and a node's `parent` lists it as a child. A parent that
    cannot be read is ADVISORY."""
    out = []
    links = doc.get("links", [])
    me = next((l.get("href") for l in links if l.get("rel") == "self"), "")
    children = [l for l in links if l.get("rel") == "child"]
    data = sorted(k for k, a in doc.get("assets", {}).items()
                  if not set(a.get("roles") or []) & NON_DATA_ROLES
                  and not (a.get("href") or "").endswith(".md"))
    if children and data:
        out.append(Finding(HARD, "tree-mixed-node",
                           f"node has {len(children)} children and data assets {data[:5]}; move the "
                           f"data into a child collection so grouping nodes are Catalogs (#762)"))
    elif children and doc.get("type") != "Catalog":
        out.append(Finding(HARD, "tree-inner-collection",
                           f"node has {len(children)} children but type {doc.get('type')!r}; a "
                           f"grouping node is a Catalog (#762, #957): run scripts/to-catalog.py"))
    parent = next((l.get("href") for l in links if l.get("rel") == "parent"), None)
    if parent and me:
        pu = urllib.parse.urljoin(me, parent)
        p = fetch(pu)
        if p is None:
            out.append(Finding(ADVISORY, "tree-parent-unreadable", f"parent {pu} could not be read"))
        else:
            pself = next((l.get("href") for l in p.get("links", []) if l.get("rel") == "self"), pu)
            kids = {urllib.parse.urljoin(pself, l.get("href", "")) for l in p.get("links", [])
                    if l.get("rel") == "child"}
            if urllib.parse.urljoin(me, me) not in kids:
                out.append(Finding(HARD, "tree-parent-mismatch",
                                   f"`parent` is {pu}, which does not list this node as a child; "
                                   f"point `parent` at the node that links here (#762)"))
    return out


THUMBNAIL_TYPES = {"image/png", "image/jpeg", "image/webp"}


def check_thumbnail(doc: dict) -> list[Finding]:
    """Portolan: a collection with a render path carries a thumbnail drawn from its default
    styling (PORTO-CORE-067), an asset with role `thumbnail` and an image type. A wrong type is
    HARD; a missing thumbnail is ADVISORY until the backfill is done (#889). Build one with
    scripts/thumbnail.py."""
    assets = doc.get("assets", {})
    thumbs = {k: a for k, a in assets.items() if "thumbnail" in (a.get("roles") or [])}
    out = [Finding(HARD, "thumbnail-type",
                   f"thumbnail '{k}' has type {a.get('type')!r}; use one of "
                   f"{sorted(THUMBNAIL_TYPES)} (PORTO-CORE-067)")
           for k, a in thumbs.items() if a.get("type") not in THUMBNAIL_TYPES]
    drawable = doc.get("renders") or any(
        "style" in (a.get("roles") or []) and "default" in a["roles"] for a in assets.values())
    if drawable and not thumbs:
        out.append(Finding(ADVISORY, "thumbnail-missing",
                           "the collection has a default style or render but no `thumbnail` "
                           "asset (PORTO-CORE-067); build one with scripts/thumbnail.py"))
    return out


def check_citation(doc: dict) -> list[Finding]:
    """Apps cite a dataset from `sci:citation`, then `sci:doi`, then a `cite-as` link (the
    geo-agent report generator, the Wallacea explorer), and print "no formal citation" when all
    three are missing (#822). ADVISORY until the backfill is done. A DOI with no `sci:citation`
    is noted too: doi.org returns the formatted text, so it is a cheap gap to close."""
    links = doc.get("links", [])
    cite_as = [l for l in links if l.get("rel") == "cite-as"]
    if not (doc.get("sci:citation") or doc.get("sci:doi") or cite_as):
        return [Finding(ADVISORY, "citation-missing",
                        "no `sci:citation`, `sci:doi` or `cite-as` link: apps cannot cite this "
                        "dataset. Add the citation in the form its producer asks for (#822).")]
    if not doc.get("sci:citation"):
        return [Finding(ADVISORY, "citation-text-missing",
                        "a DOI or `cite-as` link but no `sci:citation` text; for a DOI, "
                        "`curl -LH 'Accept: text/x-bibliography; style=apa' https://doi.org/<doi>` "
                        "gives it (#822).")]
    return []


PORTOLAN_SCHEMA_URI = re.compile(
    r"^https://schemas\.portolan-sdi\.org/portolan/v\d+\.\d+\.\d+/schema\.json$")
PORTOLAN_SCHEMA_EXAMPLE = "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json"
WEB_MAP_LINKS_PREFIX = "https://stac-extensions.github.io/web-map-links/"


def _is_mirror(doc: dict) -> bool:
    """rashid's provenance test (rules/provenance.py): a collection with a producer and
    exactly one host is a mirror unless a producer has the host's name. Anything else
    is undecidable, and the mirror rules skip it."""
    providers = [p for p in doc.get("providers") or [] if isinstance(p, dict)]
    name = lambda p: " ".join(str(p.get("name") or "").split()).casefold()
    producers = [p for p in providers if "producer" in (p.get("roles") or [])]
    hosts = [p for p in providers if "host" in (p.get("roles") or [])]
    if not producers or len(hosts) != 1 or not name(hosts[0]):
        return False
    return all(name(p) != name(hosts[0]) for p in producers)


PORTOLAN_NAMES = {"Catalog": "catalog.json", "Collection": "collection.json"}


def path_id(self_href: str) -> str:
    """Portolan id (#1060): the node's folder path from the catalog root, with the bucket
    name minus `public-`. public-tpl/landvote/collection.json -> tpl/landvote."""
    key = self_href.removeprefix(NRP + "/")
    return key.rsplit("/", 1)[0].removeprefix("public-") if "/" in key else ""


def check_portolan_layout(doc: dict) -> list[Finding]:
    """Portolan names a node by its type and its id by its folder path (#1060).
    `self` must be the node's own catalog.json / collection.json on NRP, and `id` its
    path id. Skipped for the root catalog."""
    self_href = next((l.get("href", "") for l in doc.get("links", [])
                      if l.get("rel") == "self"), "")
    if not self_href.startswith(NRP + "/") or self_href.endswith("/public-data/stac/catalog.json"):
        return []
    out = []
    want = PORTOLAN_NAMES.get(doc.get("type"))
    if want and not self_href.endswith("/" + want):
        out.append(Finding(HARD, "portolan-filename",
                           f"a {doc.get('type')} is published as `{want}` in its own folder; "
                           f"`self` is {self_href} (#1060)."))
    elif doc.get("id") != path_id(self_href):
        out.append(Finding(HARD, "portolan-path-id",
                           f"id is {doc.get('id')!r}; Portolan's id is the folder path from the "
                           f"root, {path_id(self_href)!r} (bucket name without `public-`, #1060)."))
    return out


def check_portolan_metadata(doc: dict) -> list[Finding]:
    """Portolan metadata that is additive and cheap to carry (#761 dry run, rashid 0.4.0).
    Every finding is ADVISORY until the catalog is backfilled: no collection carries these
    yet, so HARD would fail every PR. One finding per rule, naming the assets it covers.
    The rashid rule each mirrors is in the message."""
    out = []
    collection = doc.get("type") == "Collection"
    exts = [e for e in doc.get("stac_extensions") or [] if isinstance(e, str)]
    links = [l for l in doc.get("links") or [] if isinstance(l, dict)]
    assets = doc.get("assets") or {}

    if doc.get("stac_version") != "1.1.0":
        out.append(Finding(ADVISORY, "portolan-stac-version",
                           f"stac_version is {doc.get('stac_version')!r}; Portolan requires "
                           f"'1.1.0' (rashid PTL-STR-001)."))
    if not any(PORTOLAN_SCHEMA_URI.match(e) for e in exts):
        out.append(Finding(ADVISORY, "portolan-schema-uri",
                           f"stac_extensions declares no Portolan schema URI; add "
                           f"{PORTOLAN_SCHEMA_EXAMPLE} (rashid PTL-CNF-001)."))
    for rel, name, rule in (("describedby", "README.md", "FIL-003"), ("agents", "AGENTS.md", "FIL-002")):
        if not any(l.get("rel") == rel and l.get("type") == "text/markdown"
                   and str(l.get("href", "")).rstrip("/").endswith(name) for l in links):
            out.append(Finding(ADVISORY, f"portolan-{rel}-link",
                               f'no {{"rel": "{rel}", "href": "./{name}", "type": "text/markdown"}} '
                               f"link to the {name} beside this file (rashid PTL-{rule}; "
                               f"skill stac-authoring)."))
    if not collection:
        return out

    if (any(l.get("rel") == "pmtiles" for l in links)
            and not any(e.startswith(WEB_MAP_LINKS_PREFIX) for e in exts)):
        out.append(Finding(ADVISORY, "portolan-web-map-links",
                           "a `rel: pmtiles` link without the web-map-links extension in "
                           "stac_extensions; add https://stac-extensions.github.io/web-map-links/"
                           "v1.3.0/schema.json (rashid PTL-VIZ-003)."))
    no_visual = sorted(k for k, a in assets.items()
                       if is_pmtiles(a) and "visual" not in (a.get("roles") or []))
    if no_visual:
        out.append(Finding(ADVISORY, "portolan-pmtiles-visual",
                           f"PMTiles asset(s) {no_visual} lack the `visual` role "
                           f"(rashid PTL-AST-009)."))
    if _is_mirror(doc):
        if not any(l.get("rel") == "via"
                   and (l.get("type") or "").split(";")[0].strip() == "text/html"
                   for l in links):
            out.append(Finding(ADVISORY, "portolan-via-link",
                               "a mirror (producer is not the host) with no `rel: via` link of "
                               "type text/html to the upstream landing page (rashid PTL-PRO-001)."))
        if not doc.get("updated"):
            out.append(Finding(ADVISORY, "portolan-updated",
                               "a mirror with no top-level `updated` (RFC 3339) recording when "
                               "it was last synced from upstream (rashid PTL-PRO-003)."))
    untexted = sorted(k for k, a in assets.items()
                      if not all(isinstance(a.get(f), str) and a[f].strip()
                                 for f in ("title", "description")))
    if untexted:
        out.append(Finding(ADVISORY, "portolan-asset-text",
                           f"asset(s) {untexted} lack a title or description "
                           f"(rashid PTL-AST-010)."))
    # A glob href names many files, so it cannot carry one size or checksum.
    unfiled = sorted(k for k, a in assets.items()
                     if "*" not in str(a.get("href") or "")
                     and not ("file:size" in a and "file:checksum" in a))
    if unfiled:
        out.append(Finding(ADVISORY, "portolan-file-metadata",
                           f"asset(s) {unfiled} lack file:size or file:checksum (a multihash); "
                           f"best written at build time (rashid PTL-AST-003)."))
    return out


STORAGE_EXT = "https://stac-extensions.github.io/storage/v2.0.0/schema.json"
NRP_ENDPOINT = "https://s3-west.nrp-nautilus.io"


def check_partition_storage(doc: dict) -> list[Finding]:
    """An `s3://` `partition:glob` declares that its bucket is on NRP, not Amazon S3
    (Portolan PORTO-FMT-066, #1025). Clients, rashid included, read a bare `s3://` URL as
    AWS, so the collection carries a Storage v2.0.0 `storage:schemes` entry of type
    `custom-s3` whose `platform` is the NRP endpoint and whose `bucket` is the glob's.
    An asset or alternate with an `s3://` href on that bucket names the entry in
    `storage:refs`."""
    glob = doc.get("partition:glob")
    if doc.get("type") != "Collection" or not isinstance(glob, str) or not glob.startswith("s3://"):
        return []
    out = []
    bucket = glob[len("s3://"):].split("/", 1)[0]
    snippet = (f'"storage:schemes": {{"nrp": {{"type": "custom-s3", "platform": '
               f'"{NRP_ENDPOINT}", "bucket": "{bucket}"}}}}')
    if STORAGE_EXT not in (doc.get("stac_extensions") or []):
        out.append(Finding(HARD, "partition-storage-extension",
                           f"partition:glob is s3:// but stac_extensions lacks {STORAGE_EXT}."))
    schemes = doc.get("storage:schemes")
    schemes = schemes if isinstance(schemes, dict) else {}
    names = [n for n, e in schemes.items()
             if isinstance(e, dict) and e.get("type") == "custom-s3" and e.get("bucket") == bucket
             and str(e.get("platform") or "").rstrip("/") == NRP_ENDPOINT]
    if not names:
        out.append(Finding(HARD, "partition-storage-scheme",
                           f"partition:glob {glob} is read as Amazon S3: no storage:schemes "
                           f"entry names NRP and bucket {bucket!r}. Add {snippet}."))
        return out
    unref = []
    for key, a in (doc.get("assets") or {}).items():
        if not isinstance(a, dict):
            continue
        alts = a.get("alternate") if isinstance(a.get("alternate"), dict) else {}
        for where, obj in [(key, a)] + [(f"{key}.alternate.{k}", v) for k, v in alts.items()]:
            if (isinstance(obj, dict) and str(obj.get("href") or "").startswith(f"s3://{bucket}/")
                    and not set(obj.get("storage:refs") or []) & set(names)):
                unref.append(where)
    if unref:
        out.append(Finding(HARD, "partition-storage-refs",
                           f"s3:// href(s) at {sorted(unref)} need \"storage:refs\": "
                           f'["{names[0]}"].'))
    return out


STATIC_CHECKS = [
    check_license,
    check_nav_links,
    check_temporal_extent,
    check_asset_keys,
    check_asset_not_under_raw,
    check_hex_assets,
    check_vector_layers,
    check_styles,
    check_default_style_paint,
    check_render_units,
    check_table_columns_placement,
    check_parquet_columns_shape,
    check_pmtiles_link,
    check_thumbnail,
    check_citation,
    check_portolan_metadata,
    check_portolan_layout,
    check_partition_storage,
    check_tree,
    check_cng_fid,
    check_hex_dup_warning,
    check_column_description_consistency,
    check_point_note,
    check_inline_area_formula,
    check_region_title_vs_bbox,
]

# Checks about WHERE columns are written read the doc as published; every other check reads
# each asset's effective columns (resolve_columns, glen#441).
AS_PUBLISHED_CHECKS = {check_table_columns_placement, check_column_description_consistency}


# ---------------------------------------------------------------------------
# MCP client (streamable HTTP, JSON-RPC 2.0, SSE-framed replies)
# ---------------------------------------------------------------------------

DEFAULT_MCP = os.environ.get("MCP_ENDPOINT", "https://geo-query.nrp-nautilus.io/mcp")


class MCPError(Exception):
    pass


class MCPClient:
    """Minimal client for the duckdb-geo MCP server's `query` tool. Stdlib only."""

    def __init__(self, endpoint: str = DEFAULT_MCP, token: str | None = None, timeout: int = 300):
        self.endpoint = endpoint
        self.token = token or os.environ.get("MCP_AUTH_TOKEN")
        self.timeout = timeout
        self.session_id = None

    def _headers(self) -> dict:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    @staticmethod
    def _parse_sse(body: bytes) -> dict:
        """Pull the first JSON-RPC payload out of an SSE (or plain-JSON) body."""
        text = body.decode("utf-8", "replace")
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                return json.loads(line[len("data:"):].strip())
        # Some servers reply with bare JSON
        text = text.strip()
        if text:
            return json.loads(text)
        raise MCPError("empty MCP response")

    def _post(self, payload: dict, capture_session: bool = False) -> dict:
        """POST one JSON-RPC call. Any TRANSPORT-level failure (connection reset, timeout,
        or a truncated chunked body — `http.client.IncompleteRead`, seen on the long
        iucn-ranges queries) is re-raised as MCPError so callers degrade deliberately.
        Letting it escape killed the whole run with a traceback and a bare exit 1, which
        the sweep harness then scored as CLEAN — an unverified collection hiding behind a
        pass (data-workflows#509)."""
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self.endpoint, data=data, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                if capture_session:
                    sid = r.headers.get("Mcp-Session-Id") or r.headers.get("mcp-session-id")
                    if sid:
                        self.session_id = sid
                return self._parse_sse(r.read())
        except MCPError:
            raise
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
            raise MCPError(f"MCP transport failure: {type(e).__name__}: {e}") from e

    def initialize(self):
        resp = self._post({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "verify-stac", "version": "0.1"},
            },
        }, capture_session=True)
        if "error" in resp:
            raise MCPError(f"initialize failed: {resp['error']}")
        # required follow-up notification (no response expected)
        try:
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
            req = urllib.request.Request(self.endpoint, data=note, headers=self._headers(), method="POST")
            urllib.request.urlopen(req, timeout=30).read()
        except Exception:
            pass  # some servers don't require / don't reply to this

    def query(self, sql: str) -> list[dict]:
        """Run SQL via the `query` tool; return rows as a list of dicts (best-effort).
        Retried once on a transport failure, which is typically transient."""
        payload = {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "query", "arguments": {"sql_query": sql}},
        }
        try:
            resp = self._post(payload)
        except MCPError:
            time.sleep(2)
            resp = self._post(payload)
        if "error" in resp:
            raise MCPError(f"query error: {resp['error']}")
        result = resp.get("result", {})
        # MCP tool result: {"content": [{"type":"text","text": "..."}], "isError": bool}
        if result.get("isError"):
            txt = _first_text(result)
            raise MCPError(f"query tool reported error: {txt}")
        return _rows_from_tool_result(result)


def _first_text(result: dict) -> str:
    for block in result.get("content", []):
        if block.get("type") == "text":
            return block.get("text", "")
    return ""


# The duckdb-geo MCP renders at most a 50-row markdown PREVIEW and appends a warning
# ("⚠️ Showing the first 50 rows only …"). A check that row-parses that preview as if it
# were the whole result silently drops the tail — this is how check_declared_schema_matches_data
# fabricated ~110 'absent' columns on every >50-column asset (SVI, FACTS; data-workflows#509).
# Refuse to return a truncated preview: every check must compute its result server-side
# (aggregate / set-diff) so the row count stays small, or it degrades to an advisory here.
_TRUNCATED_PREVIEW_RE = re.compile(r"first\s+\d+\s+rows only", re.I)


def _rows_from_tool_result(result: dict):
    """The query tool returns a markdown table in a text block. We only need the
    single projected column's values, so parse the markdown table generically."""
    text = _first_text(result)
    # structuredContent is preferred if the server provides it
    sc = result.get("structuredContent")
    if isinstance(sc, dict) and isinstance(sc.get("rows"), list):
        return sc["rows"]
    if _TRUNCATED_PREVIEW_RE.search(text or ""):
        raise MCPError("MCP returned a truncated preview (first N rows only) — the query "
                       "must aggregate / set-diff server-side, not row-parse a large table")
    return _parse_markdown_table(text)


def _parse_markdown_table(text: str) -> list[dict]:
    rows, header, seen_sep = [], None, False
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            if header is not None and seen_sep:
                break  # table ended
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if header is None:
            header = cells
            continue
        if re.fullmatch(r"[:\-\s|]+", line):  # separator row
            seen_sep = True
            continue
        rows.append(dict(zip(header, cells)))
    return rows


# ---------------------------------------------------------------------------
# Data-backed check: values arrays == ingested DISTINCT
# ---------------------------------------------------------------------------

def _coded_columns(doc: dict):
    """Yield (asset_key, s3_path, column_name, declared_values) for every parquet
    asset column that declares a `values` array. Prefer the geoparquet asset over
    the hex asset when both carry the same column (smaller, no dup rows)."""
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset):
            continue
        href = asset.get("href", "")
        s3 = _to_s3(href)
        if not s3:
            continue
        for col in asset.get("table:columns", []):
            vals = col.get("values")
            if vals:
                yield key, s3, col.get("name", ""), vals


def _to_s3(href: str) -> str | None:
    """Map a public https NRP href to an s3:// path the MCP can read internally."""
    m = re.match(r"https?://s3-west\.nrp-nautilus\.io/(.+)$", href)
    if m:
        return "s3://" + m.group(1)
    if href.startswith("s3://"):
        return href
    return None


def _sql_str_tuples(values) -> str:
    """Render declared values as DuckDB VALUES rows of escaped string literals."""
    rows = []
    for v in values:
        s = str(v).replace("'", "''")
        rows.append(f"('{s}')")
    return ", ".join(rows)


def check_values_match_distinct(doc: dict, mcp: MCPClient) -> list[Finding]:
    """Compare each declared `values` array to the ingested DISTINCT set. The diff is
    computed *in SQL* (not by parsing a DISTINCT row-list) because the MCP query tool
    truncates large markdown tables — a parsed list would silently drop the tail and
    fabricate findings. Pushing the set-difference into DuckDB returns only the
    discrepancies, so the result is tiny and truncation-proof."""
    out = []
    seen = set()  # one (s3_path, column) may appear on multiple assets
    for asset_key, s3, col, declared in _coded_columns(doc):
        if not col or not declared or (s3, col) in seen:
            continue
        seen.add((s3, col))
        decl_rows = _sql_str_tuples(declared)
        # Normalize a trailing ".0" so an integer class code stored as a float
        # (the cng-datasets raster `mode` reducer emits the value column as DOUBLE,
        # so code 11 reads back as "11.0") compares equal to the int declared in the
        # `values` array ("11"). Genuine string codes ('FED', 'STAT') and real
        # fractional codes ('11.5') are left untouched.
        norm = lambda e: f"regexp_replace(CAST({e} AS VARCHAR), '\\.0+$', '')"
        # Treat missing-value artifacts as absence, like NULL: an empty/whitespace string
        # and the literal conversion tokens 'null'/'nan'/'none' (pandas/str(None) leakage,
        # case-insensitive) are not real category codes. Requiring them in a `values`
        # array pollutes the schema and breaks the self-describing fold — so exclude them
        # from the ingested DISTINCT set, the same way SQL NULL is already excluded.
        # Real "unknown" categories (UNK, Unknown, N/A) are intentional codes and stay.
        #
        # EXCEPTION (#511): only filter a token the schema does NOT itself declare. WDPA's
        # NO_TAKE really has a 'None' class ("no no-take zone", 1,545 rows); unconditionally
        # dropping it made the linter both hide a populated category AND report it as
        # declared-but-absent — an asymmetric, self-contradictory finding. A token that is an
        # explicit declared value is a genuine category, so keep it on the ingested side too.
        declared_norm = {str(d).strip().lower() for d in declared}
        artifact_tokens = [t for t in ("null", "nan", "none") if t not in declared_norm]
        excl = ""
        if artifact_tokens:
            toks = ", ".join("'" + t + "'" for t in artifact_tokens)
            excl = f"AND lower(trim(CAST(\"{col}\" AS VARCHAR))) NOT IN ({toks}) "
        sql = (
            f'WITH ingested AS (SELECT DISTINCT {norm(chr(34)+col+chr(34))} AS v '
            f"  FROM read_parquet('{s3}') WHERE \"{col}\" IS NOT NULL "
            f"    AND trim(CAST(\"{col}\" AS VARCHAR)) <> '' "
            f"    {excl}), "
            f"declared AS (SELECT {norm('v')} AS v FROM (VALUES {decl_rows}) t(v)) "
            f"SELECT 'missing' AS kind, v FROM ingested WHERE v NOT IN (SELECT v FROM declared) "
            f"UNION ALL "
            f"SELECT 'extra' AS kind, v FROM declared WHERE v NOT IN (SELECT v FROM ingested) "
            f"ORDER BY kind, v"
        )
        try:
            rows = mcp.query(sql)
        except MCPError as e:
            out.append(Finding(ADVISORY, "data-query-failed",
                               f"asset '{asset_key}' column '{col}': could not verify "
                               f"DISTINCT against data ({e})."))
            continue
        missing = sorted(str(r.get("v")) for r in rows if r.get("kind") == "missing")
        extra = sorted(str(r.get("v")) for r in rows if r.get("kind") == "extra")
        if missing:
            out.append(Finding(HARD, "values-incomplete",
                               f"asset '{asset_key}' column '{col}': ingested values "
                               f"{missing[:25]} are NOT in the declared `values` array — "
                               f"the code→name map is incomplete or wrong (#114/#294 class)."))
        if extra:
            out.append(Finding(ADVISORY, "values-extra",
                               f"asset '{asset_key}' column '{col}': declared values "
                               f"{extra[:25]} never appear in the data (stale or superset — "
                               f"acceptable if intentional)."))
    return out


# ---------------------------------------------------------------------------
# Advisory recall pass — candidate categoricals that declare no `values`
# ---------------------------------------------------------------------------

# Columns we already know are NOT categorical even at low cardinality.
RECALL_SKIP_NAME = re.compile(
    r"^(h\d+|_cng_fid|bbox|geometry|geom|shape)$|"
    r"fp$|fips|geoid|^st$|iso3?$|_id$|objectid|guid|uuid|"
    r"name|date|dt$|src$|source|_acres?$|area|length", re.I)
RECALL_MAX_DISTINCT = 40


def recall_pass(doc: dict, mcp: MCPClient) -> list[Finding]:
    out = []
    seen = set()
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        # Collect this asset's candidate columns, then probe them all in ONE scan.
        candidates = []
        for col in asset.get("table:columns", []):
            name = col.get("name", "")
            ctype = col.get("type", "")
            if not name or col.get("values") or name in SAFE_HEX_COLS or _is_geom_col(name):
                continue
            if RECALL_SKIP_NAME.search(name):
                continue
            # only string/short-int columns are plausible enums
            if not (ctype.startswith(("string", "varchar", "utf8")) or ctype in ("int16", "uint8", "int8")):
                continue
            if (s3, name) in seen:
                continue
            seen.add((s3, name))
            candidates.append(name)
        if not candidates:
            continue
        # One pass over the parquet instead of one scan per column, and
        # approx_count_distinct (HyperLogLog: single pass, constant memory) instead of
        # exact COUNT(DISTINCT) — the latter builds a full hash set and, on billion-row
        # datasets with a high-cardinality column (e.g. GBIF `species` ~1.4M distinct),
        # blows the query timeout. This is an ADVISORY cardinality nudge (is it ≤ N
        # distinct?), so HLL's ~2% error near the threshold is immaterial: a genuine
        # small categorical still reads small, a high-cardinality column still reads huge.
        cols_sql = ", ".join(
            f'approx_count_distinct("{n}") AS "{n}"' for n in candidates)
        sql = f"SELECT {cols_sql} FROM read_parquet('{s3}')"
        try:
            rows = mcp.query(sql)
            row = rows[0] if rows else {}
        except (MCPError, ValueError, KeyError, IndexError):
            continue
        for name in candidates:
            try:
                n = int(row[name])
            except (KeyError, ValueError, TypeError):
                continue
            if 2 <= n <= RECALL_MAX_DISTINCT:
                out.append(Finding(ADVISORY, "recall-candidate-categorical",
                                   f"asset '{key}' column '{name}' has ~{n} distinct values "
                                   f"and no `values` array — possible undocumented "
                                   f"categorical (recall-gap check)."))
    return out


# ---------------------------------------------------------------------------
# #309 §2 — NULL finest-parent-cell on very large features (HARD, clean signal)
# ---------------------------------------------------------------------------

_HEX_RE = re.compile(r"^h(\d{1,2})$")
_NULL_JOIN_NOTE = re.compile(
    r"null.{0,40}(parent|finest|coarse|join)|join.{0,40}(coarse|parent|null)|"
    r"h3_cell_to_parent|largest features.{0,40}null", re.I)


_MULTIROW_NOTE = re.compile(
    r"multiple rows per \(?feature|more than one row per \(?feature|"
    r"duplicate \(feature, cell\) rows are expected|per \(feature, cell, part\)", re.I)


_H0_GLOB = re.compile(r"h0=\*")


def _uniqueness_by_partition(mcp: MCPClient, s3: str, sql: str) -> tuple[int, int]:
    """Evaluate the (feature, cell) uniqueness counts one h0 partition at a time.

    Used only as a fallback when the whole-asset query cannot execute (see the caller).
    Not sampled: every row is still examined, and for a consistently partitioned asset the
    per-partition distinct counts sum to the global distinct count, because a
    (cell, _cng_fid) pair cannot span two h0 partitions — the cell is a descendant of the
    row's own h0.

    ⚠️ ONE BLIND SPOT, and it is a real weakening versus the whole-asset query: that
    reasoning assumes `h0` really is the res-0 parent of the row's finer cells. If a build
    wrote an inconsistent `h0`, two copies of the same (cell, _cng_fid) pair could land in
    different partitions; each partition would then see them as distinct and the sum would
    miss the duplicate. The known duplication class (the pre-2026-07-12 polyfill,
    boettiger-lab/datasets#150) duplicates rows *within* a partition and is still caught.
    This path is reached only when the alternative is no check at all, so a check with one
    blind spot beats an UNVERIFIED verdict — but it is not a reason to prefer it, and the
    whole-asset query stays the default.

    Raises MCPError if the asset is not an `h0=*` hive glob (nothing to decompose) or if
    any partition query fails, so the caller still reports the check as unverified rather
    than quietly passing a partial answer.
    """
    if not _H0_GLOB.search(s3):
        raise MCPError("asset href is not an h0=* hive glob; cannot decompose")
    # Aggregate the partition list into ONE row. Returning it as ~122 rows would be
    # refused by the truncated-preview guard, which caps results at a 50-row preview —
    # correctly, since row-parsing a truncated preview is the #509 false-positive bug.
    rows = mcp.query("SELECT string_agg(DISTINCT h0::VARCHAR, ',') AS h0s "
                     f"FROM read_parquet('{s3}')")
    raw = (rows[0].get("h0s") or "").strip() if rows else ""
    vals = [v.strip() for v in raw.split(",") if v.strip()]
    if not vals:
        raise MCPError("no h0 partition values returned")
    # Guard against a silently mangled list: these are H3 cell ids, so digits only.
    if not all(v.isdigit() for v in vals):
        raise MCPError(f"unexpected h0 partition values: {vals[:3]}")
    total = pairs = 0
    for v in vals:
        src = _H0_GLOB.sub(f"h0={v}", s3)
        row = mcp.query(sql.format(src=src))[0]
        total += int(row["total"])
        pairs += int(row["pairs"])
    return total, pairs


def check_hex_row_uniqueness(doc: dict, mcp: MCPClient) -> list[Finding]:
    """One hex row must be one (feature, cell) pair — data-workflows#509.

    The vector polyfill used to emit one row per (feature, cell, geometry PART), so any
    MultiPolygon whose parts shared a cell produced byte-identical duplicate rows. Fixed
    upstream 2026-07-12 (boettiger-lab/datasets#150 / PR #158, Pass 2 writes
    `SELECT DISTINCT *`), but every vector hex built before that date still carries the
    duplication, and nothing caught it: `COUNT(DISTINCT _cng_fid)` is unaffected, so the
    documented dedup key does not rescue a consumer, and `audit-feature-dup.py` audits
    UPSTREAM (axis-2) duplication rather than build artifacts. Confirmed live on
    ca30x30-conserved-areas-terrestrial-2025 (70,806 dup rows, up to 221 copies of one
    unit on a single cell) and padus-4-1/fee (160,293).

    HARD, because the asset's own contract ("one row per (feature, hN) pair") is false and
    every `COUNT(*)` / per-cell `SUM` over it is inflated. A genuine multi-row-per-
    (feature, cell) case does not exist by construction; if one is ever legitimate,
    document it in the asset description and this check will accept it.
    """
    out = []
    coll_desc = doc.get("description", "") or ""
    for key, asset in doc.get("assets", {}).items():
        if not (is_parquet(asset) and is_hex_asset(key, asset)):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        cols = {c.get("name", "") for c in asset.get("table:columns", [])}
        if "_cng_fid" not in cols:
            continue  # raster reduce / per-cell aggregation — no (feature, cell) grain
        # Key each row on its FINEST NON-NULL cell, not on h3:native_resolution.
        # A build that caps very large features at a coarser resolution leaves the native
        # column NULL for them (WDPA: h9 is NULL for its 1,297 biggest features, h8 is
        # complete). COUNT(DISTINCT) drops NULL keys, so keying on the native column alone
        # reports every NULL-native row as a duplicate — on WDPA that is a 77,991,738-row
        # false positive against a true count of 0. H3 ids encode their resolution, so
        # they are unique across resolutions and COALESCE is safe. The trailing literal
        # keeps an all-NULL row countable rather than silently dropped.
        hcols = sorted((c for c in cols if _HEX_RE.match(c)),
                       key=lambda n: int(_HEX_RE.match(n).group(1)), reverse=True)
        if not hcols:
            continue
        cell = "COALESCE(" + ", ".join(f'"{h}"::VARCHAR' for h in hcols) + ", 'none')"
        sql = (f"SELECT COUNT(*) AS total, COUNT(DISTINCT ({cell} || '-' || "
               f"_cng_fid::VARCHAR)) AS pairs FROM read_parquet('{{src}}')")
        try:
            rows = mcp.query(sql.format(src=s3))
            total, pairs = int(rows[0]["total"]), int(rows[0]["pairs"])
        except (MCPError, ValueError, KeyError, IndexError) as e:
            # The single-statement form is a COUNT(DISTINCT) over a synthesized string
            # across every row, which the MCP transport cannot survive on the catalog's
            # largest hexes — iucn/iucn-ranges-2025 (4,077,008,576 rows) fails it
            # reproducibly with IncompleteRead. That left the biggest collections
            # permanently UNVERIFIED, which is the #509 failure mode in a different guise.
            #
            # So fall back to evaluating the same quantity one h0 partition at a time and
            # summing. This is EXACT, not an approximation: a row's finest non-NULL cell is
            # always a descendant of that row's own h0, and the asset is hive-partitioned by
            # h0, so every row sharing a (cell, _cng_fid) pair sits in the same partition.
            # Duplicates therefore cannot span partitions, and the per-partition distinct
            # counts sum to the global distinct count. Verified against iucn-ranges-2025:
            # 4,077,008,576 rows / 4,077,008,576 pairs, matching a full cluster-side run.
            #
            # The fallback only ever runs after the single query has already failed, so
            # behaviour on every collection that verifies today is unchanged.
            try:
                total, pairs = _uniqueness_by_partition(mcp, s3, sql)
            except (MCPError, ValueError, KeyError, IndexError) as e2:
                # HARD, not advisory: this is a HARD gate, so a run in which it could not
                # execute is UNVERIFIED, not clean. Reporting it softly is how an unchecked
                # collection reads as a pass — the failure mode this issue exists to kill
                # (data-workflows#509). MCPClient.query already retries once, so a transient
                # blip does not reach here.
                out.append(Finding(HARD, "hex-row-uniqueness-check-failed",
                                   f"asset '{key}': could not check (feature, cell) "
                                   f"uniqueness ({e}; per-partition fallback: {e2})."))
                continue
        if total and pairs < total:
            desc = (asset.get("description", "") or "") + " " + coll_desc
            if _MULTIROW_NOTE.search(desc):
                continue
            dup = total - pairs
            out.append(Finding(HARD, "hex-duplicate-feature-cell-rows",
                f"asset '{key}': {dup:,} rows ({100.0*dup/total:.3f}%) are duplicate "
                f"(finest-cell, _cng_fid) pairs — one hex row must be one (feature, cell) "
                f"pair, so COUNT(*) and any per-cell SUM over this asset are inflated. "
                f"Almost certainly a vector hex built before the 2026-07-12 polyfill fix "
                f"(boettiger-lab/datasets#150); remediate with a SELECT DISTINCT * rewrite "
                f"or re-hex. See data-workflows#509."))
    return out


def check_null_hex_index(doc: dict, mcp: MCPClient) -> list[Finding]:
    """A hex column with NULLs where a coarser column is fully populated means joining
    at that resolution silently drops the very large features that have no finer cell
    (WDPA: ~38% of rows have NULL h9 while h8/h0 are complete). HARD unless the asset
    or collection description documents the NULL-parent / finest-cell fallback caveat (#880)."""
    out = []
    coll_desc = doc.get("description", "") or ""
    for key, asset in doc.get("assets", {}).items():
        if not (is_parquet(asset) and is_hex_asset(key, asset)):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        hcols = sorted((c.get("name") for c in asset.get("table:columns", [])
                        if _HEX_RE.match(c.get("name", ""))),
                       key=lambda n: int(_HEX_RE.match(n).group(1)))
        if len(hcols) < 2:
            continue
        sel = ", ".join(f'COUNT("{h}") AS {h}' for h in hcols)
        try:
            rows = mcp.query(f"SELECT COUNT(*) AS total, {sel} FROM read_parquet('{s3}')")
            r = rows[0]
            total = int(r["total"])
            nn = {h: int(r[h]) for h in hcols}
        except (MCPError, ValueError, KeyError, IndexError) as e:
            out.append(Finding(HARD, "null-hex-check-failed",
                               f"asset '{key}': could not check hex-index NULLs ({e})."))
            continue
        if not total:
            continue
        # finest = highest resolution; flag if it has NULLs a coarser col doesn't
        finest = hcols[-1]
        coarsest_full = next((h for h in hcols if nn[h] == total), None)
        if nn[finest] < total and coarsest_full and coarsest_full != finest:
            desc = (asset.get("description", "") or "") + " " + coll_desc
            if not _NULL_JOIN_NOTE.search(desc):
                pct = 100.0 * (total - nn[finest]) / total
                out.append(Finding(HARD, "hex-null-parent-undocumented",
                    f"asset '{key}': column '{finest}' is NULL for {pct:.0f}% of rows "
                    f"while '{coarsest_full}' is fully populated — joining on '{finest}' "
                    f"silently drops the largest features. Document in the description: "
                    f"use each feature's finest cell — '{finest}' where set, '{coarsest_full}' "
                    f"only where '{finest}' is NULL (via h3_cell_to_parent) — not '{coarsest_full}' "
                    f"for every row, which overstates coverage (#880)."))
    return out


# ---------------------------------------------------------------------------
# #309 §1 — per-feature row duplication on polygon assets (ADVISORY, FP-prone)
# ---------------------------------------------------------------------------

# A column that *should* be one-row-per-feature. Row-unique keys (_cng_fid, OGC_FID)
# are excluded — they never repeat, so they carry no duplication signal.
_FEATURE_ID_RE = re.compile(r"(?i).+(id|gid|uid)$")
_ROWUNIQUE = {"_cng_fid", "ogc_fid", "objectid", "fid", "gid", "uid"}
# Not feature ids — provenance/source/metadata keys that repeat by design (e.g. WDPA
# METADATAID = the source dataset, 314 distinct over 307k rows). Excluded to cut the FP.
_NOT_FEATURE_ID = re.compile(r"(?i)(metadata|source|src|provider|dataset|batch|import)")
_DEDUP_NOTE = re.compile(r"distinct|dedup|one row per|multiple rows|repeat", re.I)


def check_polygon_row_dup(doc: dict, mcp: MCPClient) -> list[Finding]:
    """Surface non-hex (polygon/point) assets where a candidate feature-id column has
    many fewer DISTINCT values than rows — i.e. the file may repeat features (ramsar:
    8,347 rows / 2,551 ramsarid). ADVISORY only: the naive rows>distinct signal
    over-flags (#309 found 4 of 5 were false positives — the column was a label not a
    key, had a high NULL fraction, or the dup rows were genuinely distinct multiparts),
    so this names the candidate + the discriminators to check rather than asserting a
    defect. Skipped when the description already documents a dedup recipe."""
    out = []
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset) or is_hex_asset(key, asset):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        if _DEDUP_NOTE.search(asset.get("description", "") or ""):
            continue
        cands = [c.get("name") for c in asset.get("table:columns", [])
                 if c.get("name") and _FEATURE_ID_RE.match(c["name"])
                 and c["name"].lower() not in _ROWUNIQUE and not _is_geom_col(c["name"])
                 and not _NOT_FEATURE_ID.search(c["name"])]
        if not cands:
            continue
        sel = ", ".join(f'COUNT(DISTINCT "{c}") AS d_{i}, COUNT("{c}") AS n_{i}'
                        for i, c in enumerate(cands))
        try:
            rows = mcp.query(f"SELECT COUNT(*) AS total, {sel} FROM read_parquet('{s3}')")
            r = rows[0]
            total = int(r["total"])
        except (MCPError, ValueError, KeyError, IndexError):
            continue
        if total < 2:
            continue
        for i, c in enumerate(cands):
            try:
                distinct = int(r[f"d_{i}"]); nonnull = int(r[f"n_{i}"])
            except (ValueError, KeyError):
                continue
            # need a meaningful repeat AND mostly-populated to be worth surfacing
            if distinct and nonnull >= 0.5 * total and total >= 1.2 * distinct:
                out.append(Finding(ADVISORY, "polygon-row-dup-candidate",
                    f"asset '{key}': COUNT(*)={total:,} but COUNT(DISTINCT \"{c}\")="
                    f"{distinct:,} (null frac {1 - nonnull/total:.0%}). Possible per-feature "
                    f"row duplication on '{c}'. Run `scripts/audit-feature-dup.py "
                    f"--key {c}` to classify REPEATED vs VARIES and confirm before "
                    f"documenting ('{c}' may be a label/provenance key, not the feature "
                    f"id — this signal over-flags), then record the verdict on the asset."))
    return out


# ---------------------------------------------------------------------------
# #534 — declared STAC schema vs actual parquet schema (per file)
# ---------------------------------------------------------------------------

# No leading `/`: consecutive hive partitions share a slash (…/Z=*/h0=*/…), and a
# leading-slash pattern consumes it, so `findall` would miss every key after the first
# (glwd's class-area-hex is partitioned Z=*/h0=*, and h0 was mis-reported absent, #509).
_PARTITION_KEY_RE = re.compile(r"([^/=]+)=\*/")
# GeoParquet 1.1 bbox-covering struct leaves: a STAC declares a single `bbox` column but
# the file stores it as a struct with these leaves. Neither the `bbox` declaration nor the
# leaves should be treated as absent/undocumented.
_BBOX_COVER = {"xmin", "ymin", "zmin", "xmax", "ymax", "zmax"}


def _partition_keys(href: str) -> set[str]:
    """Hive partition keys are supplied by the PATH (e.g. /h0=*/, /year=*/), so a file
    footer need not carry them; skip them from the declared-vs-file comparison so a
    path-only partition key is never mis-reported as an absent column."""
    return {m.lower() for m in _PARTITION_KEY_RE.findall(href)}


def _names_values(names) -> str:
    """`('a'),('b'),…` — a de-duplicated, lowercased, quote-escaped name set for a SQL
    VALUES anti-join. Callers guarantee the set is non-empty."""
    esc = sorted({str(n).lower().replace("'", "''") for n in names})
    return ", ".join(f"('{n}')" for n in esc)


def check_declared_schema_matches_data(doc: dict, mcp: MCPClient) -> list[Finding]:
    """Every column the STAC declares must exist in the parquet, and vice versa — checked
    PER FILE, not against the glob's unioned schema (data-workflows#534). A whole-glob
    DESCRIBE shows a column present if ANY file has it, hiding a heterogeneous hole like
    rfmo/rfb (#520: `_cng_fid` absent from 22/121 files). Footer reads only, no row scan.

      declared but absent from EVERY file  -> HARD (stale STAC; a metadata fix)
      declared but absent from SOME files  -> HARD (heterogeneous; a data rebuild)
      present in data, undocumented        -> ADVISORY (self-describing contract; kept
                                              advisory because nested/covering leaves make
                                              a hard extra-column failure FP-prone)

    The declared-vs-present set difference is computed IN SQL, returning only the
    discrepancies, because the MCP `query` tool caps its output at a 50-row markdown
    preview — a wide asset (SVI: 162 columns) row-parsed in Python would silently drop
    every column past row 50 and fabricate ~110 'absent' findings (data-workflows#509).
    The HARD (absent/heterogeneous) and ADVISORY (undocumented) diffs run as separate
    queries so a large undocumented set can't truncate away the critical HARD result.
    """
    out = []
    for key, asset in doc.get("assets", {}).items():
        if not is_parquet(asset):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        declared = [c.get("name", "") for c in asset.get("table:columns", []) if c.get("name")]
        if not declared:
            continue  # parquet-no-table-columns already HARD-flags a missing schema
        part_keys = _partition_keys(asset.get("href", ""))
        declared_lower = {n.lower() for n in declared}
        has_bbox = "bbox" in declared_lower
        # Names to verify present: exclude path-supplied partition keys, the writer-named
        # geometry column, and bbox (validated separately as a possible covering struct).
        to_check = {n for n in declared_lower
                    if n not in part_keys and n not in GEOM_COLS and n != "bbox"}
        # `present` (leaves, physical type NOT NULL) is used for the bbox-covering leaves.
        # `present_all` ALSO keeps the parquet GROUP nodes (physical type NULL) — a top-level
        # LIST or STRUCT column (`country_codes VARCHAR[]`, Overture `names`/`sources`) is a
        # group node whose only leaf is the internal `element`/`value`, so matching declared
        # names against leaves alone false-flagged every nested column absent (#509). The
        # parquet LIST/MAP internal names are excluded so they never mask a real absence.
        base = (f"WITH sch AS (SELECT lower(name) AS name, file_name, type "
                f"FROM parquet_schema('{s3}')), "
                f"files AS (SELECT COUNT(DISTINCT file_name) AS total FROM sch), "
                f"present AS (SELECT name, COUNT(DISTINCT file_name) AS nf FROM sch "
                f"WHERE type IS NOT NULL GROUP BY 1), "
                f"present_all AS (SELECT name, COUNT(DISTINCT file_name) AS nf FROM sch "
                f"WHERE name NOT IN ('list','element','key_value','key','value') GROUP BY 1) ")
        try:
            total = int(mcp.query(base + "SELECT total FROM files")[0]["total"])
            parts = []
            if to_check:
                parts.append(
                    f"SELECT d.name AS name, COALESCE(p.nf,0) AS nf "
                    f"FROM (VALUES {_names_values(to_check)}) d(name) "
                    f"LEFT JOIN present_all p ON p.name = d.name "
                    f"WHERE COALESCE(p.nf,0) < (SELECT total FROM files)")
            if has_bbox:
                cover = ", ".join(f"'{c}'" for c in sorted(_BBOX_COVER))
                # bbox is present if declared directly (a struct group node, so present_all)
                # OR stored as its covering leaves (present)
                bexpr = (f"COALESCE((SELECT nf FROM present_all WHERE name='bbox'), "
                         f"(SELECT MIN(nf) FROM present WHERE name IN ({cover})), 0)")
                parts.append(f"SELECT 'bbox' AS name, {bexpr} AS nf "
                             f"WHERE {bexpr} < (SELECT total FROM files)")
            hard_rows = mcp.query(base + " UNION ALL ".join(parts)) if parts else []
        except (MCPError, ValueError, KeyError, IndexError) as e:
            out.append(Finding(HARD, "schema-match-check-failed",
                               f"asset '{key}': could not read parquet footers ({e})."))
            continue
        if not total:
            continue
        for r in hard_rows:
            try:
                nm, nf = str(r["name"]), int(r["nf"])
            except (KeyError, ValueError, TypeError):
                continue
            if nf == 0:
                out.append(Finding(HARD, "declared-column-absent",
                    f"asset '{key}': STAC declares column '{nm}' but it is absent from "
                    f"all {total} parquet file(s) — a stale/incorrect schema; fix the STAC "
                    f"table:columns."))
            else:
                out.append(Finding(HARD, "declared-column-heterogeneous",
                    f"asset '{key}': STAC declares column '{nm}' but it is missing from "
                    f"{total - nf} of {total} parquet file(s) — a partial/mixed-vintage "
                    f"build; rebuild the asset. See data-workflows#534/#520."))
        # ADVISORY: columns present in every file but undeclared. Excludes the parquet
        # LIST/MAP internal names so a nested column's `element`/`value` leaf is never
        # mis-reported as an undocumented column. Separate query so a truncation on a large
        # undocumented set (guarded in _rows_from_tool_result) is caught here and skipped,
        # not dropping the HARD result above.
        keep = declared_lower | part_keys | GEOM_COLS | _BBOX_COVER | {"bbox"}
        try:
            undoc = mcp.query(
                base + f"SELECT p.name AS name FROM present p, files "
                f"WHERE p.nf = files.total "
                f"AND p.name NOT IN ('list','element','key_value','key','value') "
                f"AND p.name NOT IN (SELECT name FROM (VALUES {_names_values(keep)}) k(name))")
        except (MCPError, ValueError, KeyError, IndexError):
            undoc = []  # truncated/failed advisory — non-critical
        for r in undoc:
            nm = str(r.get("name", ""))
            if nm:
                out.append(Finding(ADVISORY, "undocumented-column",
                    f"asset '{key}': parquet column '{nm}' is present in all {total} "
                    f"file(s) but not declared in table:columns — add it (assets must be "
                    f"self-describing) or confirm it is intentional."))
    return out


# ---------------------------------------------------------------------------
# #535 — a vector hex must hold every feature of its flat GeoParquet
# ---------------------------------------------------------------------------

# A documented shortfall: prose on the hex asset (or the collection) explaining why the
# hex holds fewer features than the flat. TWO legitimate causes exist and both must match
# — a sub-cell footprint (a feature smaller than one cell polyfills to zero cells) and a
# geometry the polyfill cannot handle (the antimeridian-crossing case, data-workflows#520).
# The subject may be SINGULAR: "block group GEOID 020160001001 … is absent from the hex".
# Requiring the plural word "features" HARD-failed census/acs-2020-2024/blockgroup, which
# documents its one missing feature correctly (data-workflows#509).
_COVERAGE_NOTE = re.compile(
    r"sub-?cell"
    r"|smaller than (one|a)[^.]{0,20}cell"
    r"|no hex cell"
    r"|zero cells?"
    r"|polyfill\w*[^.]{0,20}zero"
    r"|(cannot|can ?not|could not|can't)[^.]{0,30}polyfill"
    r"|absent from the hex"
    r"|not (present|included) in the hex"
    r"|hex covers [\d,]+ of [\d,]+", re.I)


def _asset_has_geom(asset: dict) -> bool:
    return any(_is_geom_col(c.get("name", "")) for c in asset.get("table:columns", []))


def _asset_stem(key: str) -> str:
    for suf in ("-hex", "-parquet"):
        if key.endswith(suf):
            return key[: -len(suf)]
    return key


def check_hex_holds_all_features(doc: dict, mcp: MCPClient) -> list[Finding]:
    """A vector hex must contain every feature of its flat GeoParquet — data-workflows#535.
    A dropped feature (rfmo/rfb lost CCAMLR, #520) leaves the schema and every partition
    intact, so no schema/dup check sees it; only a flat-vs-hex feature-count comparison does.

    Keyed on `_cng_fid` (the #369 one-per-input-row id): flat COUNT(*) == flat
    COUNT(DISTINCT _cng_fid), and the hex must show the same COUNT(DISTINCT _cng_fid) once
    the feature->cell expansion is collapsed. Raster-derived hexes (no `_cng_fid`, no
    feature concept) are skipped. A NULL `_cng_fid` makes the comparison untrustworthy —
    #534 / the #369 check own that HARD, so here it downgrades to an advisory rather than
    reporting a wrong number.
    """
    out = []
    assets = doc.get("assets", {})
    flats, hexes = {}, {}
    for key, asset in assets.items():
        if not is_parquet(asset):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        if is_hex_asset(key, asset):
            cols = {c.get("name", "").lower() for c in asset.get("table:columns", [])}
            if "_cng_fid" in cols:  # vector hex only — a raster reduce has no feature id
                hexes[key] = (s3, asset)
        elif _asset_has_geom(asset):   # a vector flat GeoParquet (has a geometry column)
            flats.setdefault(_asset_stem(key), (key, s3))
    for hkey, (h_s3, h_asset) in hexes.items():
        flat = flats.get(_asset_stem(hkey))
        if flat is None and len(flats) == 1 and len(hexes) == 1:
            flat = next(iter(flats.values()))  # single flat + single hex: pair them
        if flat is None:
            continue  # cannot confidently pair (multi-layer with no stem match)
        fkey, f_s3 = flat
        try:
            flat_n = int(mcp.query(
                f"SELECT COUNT(*) AS n FROM read_parquet('{f_s3}')")[0]["n"])
            hrow = mcp.query(
                "SELECT COUNT(DISTINCT _cng_fid) AS d, "
                "COUNT(*) FILTER (WHERE _cng_fid IS NULL) AS nulls "
                f"FROM read_parquet('{h_s3}')")[0]
            hex_n, hex_nulls = int(hrow["d"]), int(hrow["nulls"])
        except (MCPError, ValueError, KeyError, IndexError) as e:
            out.append(Finding(HARD, "hex-coverage-check-failed",
                               f"asset '{hkey}': could not compare feature coverage vs "
                               f"'{fkey}' ({e})."))
            continue
        if hex_nulls:
            out.append(Finding(ADVISORY, "hex-coverage-unverifiable",
                f"asset '{hkey}': _cng_fid is NULL on {hex_nulls:,} row(s), so feature "
                f"coverage vs '{fkey}' cannot be verified until the key is fixed "
                f"(see the schema / _cng_fid checks)."))
            continue
        if hex_n == flat_n:
            continue
        if hex_n < flat_n:
            desc = ((h_asset.get("description", "") or "") + " "
                    + (doc.get("description", "") or ""))
            if _COVERAGE_NOTE.search(desc):
                continue  # documented legitimate shortfall (sub-cell geometries)
            out.append(Finding(HARD, "hex-missing-features",
                f"asset '{hkey}' holds {hex_n} of {flat_n} features from '{fkey}' "
                f"(hex COUNT(DISTINCT _cng_fid) vs flat COUNT(*)) — {flat_n - hex_n} "
                f"feature(s) silently dropped from the hex (data-workflows#535/#520). "
                f"Re-hex; if a shortfall is legitimate (a feature smaller than one cell "
                f"polyfills to zero cells), document it in the asset description."))
        else:  # hex_n > flat_n
            out.append(Finding(HARD, "hex-extra-features",
                f"asset '{hkey}' has {hex_n} distinct _cng_fid but the flat '{fkey}' has "
                f"only {flat_n} rows — the hex carries feature ids absent from the flat "
                f"(inconsistent build)."))
    return out


# ---------------------------------------------------------------------------
# #549 — a vector hex must share the flat GeoParquet's _cng_fid numbering
# ---------------------------------------------------------------------------

# Columns that cannot serve as an identity witness: the row-unique ids, the H3
# index columns, and the geometry/bbox scaffolding. A witness must be a plain
# per-feature attribute carried verbatim onto every hex cell.
_WITNESS_SKIP = re.compile(
    r"^(h\d+|_cng_fid|ogc_fid|objectid|fid|gid|uid|bbox|geometry|geom|shape)$", re.I)
# Preferred witnesses first: a stable source id / name is least likely to be
# re-typed and most likely to vary across features.
_WITNESS_PREF = ("geoid", "geoidfq", "geoidfull", "name", "namelsad", "stusps", "statefp")


def _pick_witness(flat_cols: dict, hex_cols: dict) -> str | None:
    """A shared, non-id attribute column present on both assets to compare on."""
    shared = {c for c in set(flat_cols) & set(hex_cols) if not _WITNESS_SKIP.match(c)}
    if not shared:
        return None
    for pref in _WITNESS_PREF:
        if pref in shared:
            return pref
    strs = sorted(c for c in shared
                  if any(t in (flat_cols.get(c, "") or "").lower()
                         for t in ("char", "string", "varchar", "utf8")))
    return strs[0] if strs else sorted(shared)[0]


def check_hex_fid_matches_flat(doc: dict, mcp: MCPClient) -> list[Finding]:
    """A vector hex must carry the SAME `_cng_fid` numbering as its flat GeoParquet
    (data-workflows#549).

    `_cng_fid` is the universal per-feature id (#369). The #369 presence check and the
    #535 cardinality check both pass when a hex merely *renumbers* the features — e.g. a
    custom derive step that assigned its own ROW_NUMBER instead of carrying the flat's id
    (census-2024 state/county did exactly this, agreeing with the flat on only 10/56 and
    1/3,235 features). The id then points at a different feature depending on which asset
    you read. Caught here by joining hex->flat on `_cng_fid` and asserting a shared
    per-feature attribute (a source id / name) agrees. Raster-derived hexes have no
    `_cng_fid` and are skipped; a witness that is constant across the whole flat cannot
    distinguish a permutation, so that downgrades to advisory rather than a wrong pass.
    """
    out = []
    assets = doc.get("assets", {})
    flats, hexes = {}, {}
    for key, asset in assets.items():
        if not is_parquet(asset):
            continue
        s3 = _to_s3(asset.get("href", ""))
        if not s3:
            continue
        cols = {c.get("name", "").lower(): (c.get("type", "") or "")
                for c in asset.get("table:columns", [])}
        if is_hex_asset(key, asset):
            if "_cng_fid" in cols:
                hexes[key] = (s3, cols)
        elif _asset_has_geom(asset):
            if "_cng_fid" in cols:
                flats.setdefault(_asset_stem(key), (key, s3, cols))
    for hkey, (h_s3, h_cols) in hexes.items():
        flat = flats.get(_asset_stem(hkey))
        if flat is None and len(flats) == 1 and len(hexes) == 1:
            flat = next(iter(flats.values()))  # single flat + single hex: pair them
        if flat is None:
            continue
        fkey, f_s3, f_cols = flat
        witness = _pick_witness(f_cols, h_cols)
        if witness is None:
            out.append(Finding(ADVISORY, "hex-fid-identity-unverifiable",
                f"asset '{hkey}': shares no non-id attribute column with flat '{fkey}', "
                f"so the flat<->hex _cng_fid numbering cannot be verified."))
            continue
        try:
            row = mcp.query(
                f'WITH h AS (SELECT DISTINCT _cng_fid, "{witness}" AS w '
                f"FROM read_parquet('{h_s3}')), "
                f'f AS (SELECT _cng_fid, "{witness}" AS w FROM read_parquet(\'{f_s3}\')) '
                "SELECT COUNT(*) AS n_join, "
                "COUNT(*) FILTER (WHERE h.w IS DISTINCT FROM f.w) AS mism, "
                "COUNT(DISTINCT f.w) AS fdist "
                "FROM h JOIN f USING (_cng_fid)")[0]
            matched, mism, fdist = int(row["n_join"]), int(row["mism"]), int(row["fdist"])
        except (MCPError, ValueError, KeyError, IndexError) as e:
            out.append(Finding(HARD, "hex-fid-identity-check-failed",
                f"asset '{hkey}': could not compare _cng_fid numbering vs '{fkey}' ({e})."))
            continue
        if fdist <= 1:
            out.append(Finding(ADVISORY, "hex-fid-identity-unverifiable",
                f"asset '{hkey}': the only shared attribute ('{witness}') is constant "
                f"across '{fkey}', so a _cng_fid permutation cannot be detected."))
            continue
        if mism:
            out.append(Finding(HARD, "hex-fid-mismatch",
                f"asset '{hkey}': _cng_fid identifies a different feature than the flat "
                f"'{fkey}' on {mism:,} of {matched:,} ids (join on _cng_fid; '{witness}' "
                f"disagrees) — the hex was built with its own feature numbering instead of "
                f"carrying the flat's _cng_fid (data-workflows#549). Rebuild the hex so it "
                f"preserves the flat's _cng_fid: the standard cng-datasets vector path does "
                f"this automatically; a custom derive step must SELECT the flat's _cng_fid."))
    return out


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def verify(source: str, do_data: bool = True, do_recall: bool = True,
           mcp: MCPClient | None = None,
           collect: list[tuple[str, dict]] | None = None) -> tuple[str, list[Finding]]:
    try:
        doc = load_doc(source)
    except Exception as e:
        return source, [Finding(HARD, "load-error", f"could not load STAC: {e}")]

    collection_id = doc.get("id", source)
    # Cross-collection checks need every doc in the run; gather them here so the docs are
    # loaded exactly once. Optional, so the 2-tuple return stays as callers expect.
    if collect is not None:
        collect.append((collection_id, doc))
    findings: list[Finding] = []
    resolved = resolve_columns(doc)
    for check in STATIC_CHECKS:
        findings.extend(check(doc if check in AS_PUBLISHED_CHECKS else resolved))

    # Reuse the two standalone linters (these fetch/parse the doc themselves, so hand them
    # the resolved doc as a file when the collection carries a column dictionary).
    linted = source
    if resolved is not doc:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(resolved, tmp)
        tmp.close()
        linted = tmp.name
    try:
        findings.extend(run_sibling_linter(_categorical, linted, "categorical"))
        findings.extend(run_sibling_linter(_pmtiles, linted, "pmtiles-fields"))
    finally:
        if linted != source:
            os.unlink(linted)
    doc = resolved  # the data-backed checks compare effective columns with the files

    if do_data or do_recall:
        client = mcp
        if client is None:
            client = MCPClient()
            try:
                client.initialize()
            except Exception as e:
                # Data checks that cannot run are not a pass: a dead route or a missing
                # key let CI skip every data check and report green (#897). The recall
                # pass alone (--no-data) stays advisory so the static run needs no key.
                findings.append(Finding(
                    HARD if do_data else ADVISORY, "mcp-unavailable",
                    f"data checks could not run — MCP not reachable ({client.endpoint}): {e}"
                    + (". UNVERIFIED, not clean." if do_data else "")))
                client = None
        if client is not None:
            if do_data:
                # A data-backed check that CANNOT RUN is not a pass. Each is dispatched so a
                # transport failure becomes a HARD `data-check-failed` naming the check,
                # rather than an uncaught traceback: an escaping exception exited 1 with no
                # [HARD] line, which the sweep harness scored as CLEAN — the collection read
                # as verified when nothing had been checked (data-workflows#509).
                for label, fn in (
                        ("values-vs-distinct", check_values_match_distinct),
                        ("declared-schema-vs-data", check_declared_schema_matches_data),  # #534
                        ("hex-holds-all-features", check_hex_holds_all_features),         # #535
                        ("hex-fid-matches-flat", check_hex_fid_matches_flat),             # #549
                        ("null-hex-index", check_null_hex_index),            # #309 §2
                        ("hex-row-uniqueness", check_hex_row_uniqueness),    # #509
                        ("polygon-row-dup", check_polygon_row_dup),          # #309 §1
                ):
                    try:
                        findings.extend(fn(doc, client))
                    except MCPError as e:
                        findings.append(Finding(HARD, "data-check-failed",
                            f"the '{label}' data check could not run ({e}) — this collection "
                            f"is UNVERIFIED for that check, not clean. Re-run it."))
            if do_recall:
                findings.extend(recall_pass(doc, client))
    if do_data:
        findings.extend(check_render_range(doc))  # TiTiler, not the MCP (#881)

    return collection_id, findings


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("sources", nargs="*",
                   help="STAC collection URL(s) or local path(s).")
    p.add_argument("--bucket", help="Bucket (with --dataset) to derive the collection URL.")
    p.add_argument("--dataset", default="",
                   help="Dataset path under the bucket (e.g. census-2024/tract). "
                        "Empty = bucket-level collection.")
    p.add_argument("--yaml", nargs="*", default=[],
                   help="Generated workflow YAML file(s); derive collection target(s) "
                        "from their s3:// paths (used by CI on changed catalog/** files).")
    p.add_argument("--no-data", action="store_true",
                   help="Skip the MCP-backed DISTINCT check (static + recall only).")
    p.add_argument("--no-recall", action="store_true",
                   help="Skip the advisory recall pass.")
    p.add_argument("--strict", action="store_true",
                   help="Promote the geoparquet-no-geom and unknown-SPDX advisories to hard.")
    args = p.parse_args()

    sources = list(args.sources)
    if args.bucket:
        sources.append(derive_url(args.bucket, args.dataset))
    if args.yaml:
        targets = set()
        for path in args.yaml:
            try:
                targets |= targets_from_yaml(Path(path).read_text())
            except OSError as e:
                print(f"[warn] could not read {path}: {e}", file=sys.stderr)
        for bucket, dataset in sorted(targets):
            # De-dup (below) collapses datasets that share a collection to one check.
            sources.append(resolve_collection_url(bucket, dataset))
        if not targets:
            print("No dataset collection targets derived from the given YAML(s) — "
                  "nothing to verify.", file=sys.stderr)
    if not sources:
        # --yaml with no derivable targets is a clean no-op (e.g. a sync/infra PR).
        if args.yaml:
            sys.exit(0)
        p.error("provide a collection URL/path, --bucket [--dataset], or --yaml FILE.")
    # de-dup while preserving order
    sources = list(dict.fromkeys(sources))

    total_hard = 0
    loaded: list[tuple[str, dict]] = []
    for src in sources:
        collection_id, findings = verify(
            src, do_data=not args.no_data, do_recall=not args.no_recall, collect=loaded)
        if args.strict:
            for f in findings:
                if f.code in ("geoparquet-no-geom-column", "license-unknown-spdx"):
                    f.severity = HARD
        hard = [f for f in findings if f.severity == HARD]
        adv = [f for f in findings if f.severity == ADVISORY]
        print(f"\n=== {collection_id} ({src}) ===", file=sys.stderr)
        for f in hard:
            print(f.render(collection_id), file=sys.stderr)
        for f in adv:
            print(f.render(collection_id), file=sys.stderr)
        if not findings:
            print("  ✓ all checks passed", file=sys.stderr)
        else:
            print(f"  {len(hard)} hard, {len(adv)} advisory", file=sys.stderr)
        total_hard += len(hard)

    # Cross-collection pass: needs the whole run, so it cannot live in STATIC_CHECKS.
    cross = check_license_consistency(loaded)
    if cross:
        print("\n=== cross-collection ===", file=sys.stderr)
        for cid, f in cross:
            print(f.render(cid), file=sys.stderr)
            if f.severity == HARD:
                total_hard += 1

    if total_hard:
        print(f"\nFAIL: {total_hard} hard finding(s) across {len(sources)} collection(s).",
              file=sys.stderr)
        sys.exit(1)
    print(f"\nPASS: no hard findings across {len(sources)} collection(s).", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()
