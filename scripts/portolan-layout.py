#!/usr/bin/env python3
"""Move the catalog to Portolan names (#1060): forward copy, flip, backward copy.

Portolan names a catalog node `catalog.json` and a collection node `collection.json`, one
node per folder. Ours are all `stac-collection.json` (or `<name>-stac-collection.json` where
several share a folder). During the move both trees are published: the live
`stac-collection.json` files stay the source, and this script derives the new ones from them.
Edit the live files, never the derived ones; the next run overwrites the derived ones.

    portolan-layout.py plan     OUT_DIR  # step 1: crawl the old tree, write the new files under
                                         # OUT_DIR/<bucket>/<key>, OUT_DIR/plan.tsv (old key, new
                                         # key, type, moved) and OUT_DIR/copies.tsv (AGENTS.md to
                                         # copy into a moved node's folder). Refused after the flip.
    portolan-layout.py flip     OUT_DIR  # step 2: `plan`, plus the root repointed at the new
                                         # files (OUT_DIR/public-data/stac/catalog.json) and the
                                         # name map to keep (OUT_DIR/public-data/stac/old-names.tsv)
    portolan-layout.py backport OUT_DIR  # after the flip: write each old-named file from its
                                         # Portolan file, for apps that still read the old URLs

After the flip the Portolan files are the source and the old names are generated from them:
`backport` keeps each old file's own `id` (apps may key on it), points `self` at the old URL and
writes every other relative href as an absolute URL, so the old file reads the same wherever it
is fetched from. Old-named structural links lead to old-named files, so an app walking the old
files stays on them.

Reads over https by default; with RCLONE_REMOTE=nrp it reads `nrp:<bucket>/<key>` instead
(inside a job, over the internal endpoint).

Mapping, per node reached from the root:
  * the root `public-data/stac/catalog.json` is not rewritten here (step 2 repoints it);
  * a Catalog `<dir>/stac-collection.json` -> `<dir>/catalog.json`;
  * a Collection `<dir>/stac-collection.json` -> `<dir>/collection.json`;
  * a Collection `<dir>/<name>-stac-collection.json` or `<dir>/<name>-stac.json`, which shares
    its folder -> `<dir>/<name>/collection.json`.
Each node's `id` becomes its folder path from the root, as Portolan requires of nested
collections: the bucket name without `public-`, then the folders below it
(`public-tpl/landvote/collection.json` -> `tpl/landvote`). The live files keep their old
ids until they stop being the source.
Links between nodes in the same bucket become relative; links to the root or another bucket
stay absolute. `self` is the node's new absolute URL. Asset hrefs are absolute and data does
not move, so assets are unchanged; a relative href (./AGENTS.md, ./README.md) of a node that
moves into a subfolder is rebased so it still names the same file, except its `./AGENTS.md`
link: the generic AGENTS.md (#1057) is copied into the new folder instead.
"""
import concurrent.futures as cf
import json
import os
import posixpath
import re
import subprocess
import sys
from urllib.parse import urljoin

NRP = "https://s3-west.nrp-nautilus.io/"
ROOT = NRP + "public-data/stac/catalog.json"
OLD_NAMES = NRP + "public-data/stac/old-names.tsv"
STRUCTURAL = {"root", "parent", "child", "item", "collection"}
SHARED = re.compile(r"^(?P<name>.+?)-stac(?:-collection)?\.json$")


def key_of(url: str) -> str:
    if not url.startswith(NRP):
        raise ValueError(f"not an NRP url: {url}")
    return url[len(NRP):]


def fetch(url: str) -> dict:
    return json.loads(fetch_bytes(url))


def fetch_bytes(url: str) -> bytes:
    remote = os.environ.get("RCLONE_REMOTE")
    cmd = (["rclone", "cat", f"{remote}:{key_of(url)}", "--retries", "5", "--low-level-retries", "10"]
           if remote else ["curl", "-sf4", "--retry", "5", "--retry-all-errors", url])
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"cannot read {url}: {r.stderr.decode()[-300:]}")
    return r.stdout


def crawl(root: str = ROOT) -> dict[str, dict]:
    """Every node reachable from root through child links: {url: doc}."""
    docs, frontier = {}, [root]
    with cf.ThreadPoolExecutor(16) as ex:
        while frontier:
            frontier = [u for u in dict.fromkeys(frontier) if u not in docs]
            for u, d in zip(frontier, ex.map(fetch, frontier)):
                docs[u] = d
            frontier = [urljoin(u, l["href"]) for u in frontier for l in docs[u].get("links", [])
                        if l.get("rel") == "child" and l.get("href")]
    return docs


def new_url(url: str, doc: dict) -> str:
    if url == ROOT:
        return url
    base, name = url.rsplit("/", 1)
    if name == "stac-collection.json":
        return f"{base}/{'catalog' if doc.get('type') == 'Catalog' else 'collection'}.json"
    m = SHARED.match(name)
    if m and doc.get("type") == "Collection":
        return f"{base}/{m['name']}/collection.json"
    raise ValueError(f"no Portolan name for {url} ({doc.get('type')})")


def bucket(url: str) -> str:
    return key_of(url).split("/", 1)[0]


def path_id(url: str) -> str:
    """Portolan id: folder path from the root, bucket without its `public-` prefix."""
    return posixpath.dirname(key_of(url)).removeprefix("public-")


def relative(target: str, frm: str) -> str:
    """href for target as written in the document at frm."""
    rel = posixpath.relpath(key_of(target), posixpath.dirname(key_of(frm)))
    return rel if rel.startswith("../") else "./" + rel


def transform(doc: dict, old: str, new: str, mapping: dict[str, str]) -> dict:
    out = json.loads(json.dumps(doc))
    out["id"] = path_id(new)
    moved = posixpath.dirname(old) != posixpath.dirname(new)

    def rebase(href: str) -> str:
        if not href or re.match(r"^[a-z][a-z0-9+.-]*:", href):
            return href
        return relative(urljoin(old, href), new) if moved else href

    links = []
    for l in out.get("links", []):
        l = dict(l)
        href = l.get("href", "")
        absolute = urljoin(old, href)
        if l.get("rel") == "self":
            l["href"] = new
        elif absolute in mapping:
            target = mapping[absolute]
            same = target != ROOT and bucket(target) == bucket(new)
            l["href"] = relative(target, new) if same and l.get("rel") in STRUCTURAL else target
        elif moved and l.get("rel") == "agents" and href == "./AGENTS.md":
            l["href"] = href            # the job copies the generic AGENTS.md into the new folder
        else:
            l["href"] = rebase(href)
        links.append(l)
    out["links"] = links
    for a in (out.get("assets") or {}).values():
        if "href" in a:
            a["href"] = rebase(a["href"])
    return out


def write(out_dir: str, url: str, doc: dict) -> None:
    path = os.path.join(out_dir, key_of(url))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")


def flipped(root: dict) -> bool:
    return any(l.get("rel") == "child" and l.get("href", "").endswith(("/catalog.json", "/collection.json"))
               for l in root.get("links", []))


def plan(out_dir: str, flip: bool = False) -> int:
    docs = crawl()
    if flipped(docs[ROOT]):
        raise SystemExit("the root already links the Portolan files: they are the source now. "
                         "Edit them; `backport` writes the old names.")
    mapping = {u: new_url(u, d) for u, d in docs.items()}
    dup = {v for v in mapping.values() if list(mapping.values()).count(v) > 1}
    if dup:
        raise SystemExit(f"two nodes map to one file: {sorted(dup)}")
    clash = {u for u in mapping.values() if u in docs and u != ROOT}
    if clash:
        raise SystemExit(f"a new name is already a live node: {sorted(clash)}")
    rows, copies = [], []
    for old, doc in docs.items():
        new = mapping[old]
        if old == ROOT:
            continue
        write(out_dir, new, transform(doc, old, new, mapping))
        moved = posixpath.dirname(old) != posixpath.dirname(new)
        rows.append(f"{key_of(old)}\t{key_of(new)}\t{doc.get('type')}\t{'moved' if moved else ''}")
        if moved:
            copies.append(f"{posixpath.dirname(key_of(old))}/AGENTS.md\t{posixpath.dirname(key_of(new))}/AGENTS.md")
    with open(os.path.join(out_dir, "plan.tsv"), "w") as f:
        f.write("\n".join(sorted(rows)) + "\n")
    with open(os.path.join(out_dir, "copies.tsv"), "w") as f:
        f.write("".join(c + "\n" for c in sorted(copies)))
    print(f"{len(rows)} nodes; {sum(r.endswith('moved') for r in rows)} move into their own folder")
    if flip:
        root = json.loads(json.dumps(docs[ROOT]))
        for l in root.get("links", []):
            if l.get("rel") == "child":
                l["href"] = mapping[urljoin(ROOT, l["href"])]
        write(out_dir, ROOT, root)
        names = os.path.join(out_dir, key_of(OLD_NAMES))
        with open(names, "w") as f:
            f.write("".join(f"{key_of(o)}\t{key_of(n)}\n" for o, n in sorted(mapping.items()) if o != ROOT))
        print(f"root repointed at {sum(l.get('rel') == 'child' for l in root['links'])} children")
    return 0


def backport(out_dir: str) -> int:
    """Write each old-named file from its Portolan file (after the flip)."""
    pairs = [line.split("\t") for line in fetch_bytes(OLD_NAMES).decode().splitlines() if line]
    old_of = {NRP + n: NRP + o for o, n in pairs}
    docs = crawl()
    if not flipped(docs[ROOT]):
        raise SystemExit("the root still links the old files; run `flip` first")
    missing = sorted(set(old_of) - set(docs))
    if missing:
        print(f"warning: {len(missing)} mapped node(s) no longer in the tree, left as they are: "
              f"{missing[:5]}", file=sys.stderr)
    with cf.ThreadPoolExecutor(16) as ex:
        olds = dict(zip(old_of.values(), ex.map(lambda u: fetch(u).get("id"), old_of.values())))
    rows = []
    for new, doc in docs.items():
        old = old_of.get(new)
        if not old:
            continue          # a node made after the flip has no old name
        out = json.loads(json.dumps(doc))
        out["id"] = olds.get(old) or out.get("id")
        for l in out.get("links", []):
            href = urljoin(new, l.get("href", ""))
            l["href"] = old if l.get("rel") == "self" else (
                old_of.get(href, href) if l.get("rel") in STRUCTURAL else href)
        for a in (out.get("assets") or {}).values():
            if "href" in a:
                a["href"] = urljoin(new, a["href"])
        write(out_dir, old, out)
        rows.append(f"{key_of(old)}\t{key_of(new)}")
    with open(os.path.join(out_dir, "backport.tsv"), "w") as f:
        f.write("".join(r + "\n" for r in sorted(rows)))
    print(f"{len(rows)} old-named files written")
    return 0


if __name__ == "__main__":
    cmds = {"plan": plan, "flip": lambda d: plan(d, flip=True), "backport": backport}
    if len(sys.argv) != 3 or sys.argv[1] not in cmds:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(cmds[sys.argv[1]](sys.argv[2]))
