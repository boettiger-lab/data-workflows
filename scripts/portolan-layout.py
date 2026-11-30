#!/usr/bin/env python3
"""Write the Portolan-shaped copy of the catalog beside the live files (#1060, step 1).

Portolan names a catalog node `catalog.json` and a collection node `collection.json`, one
node per folder. Ours are all `stac-collection.json` (or `<name>-stac-collection.json` where
several share a folder). During the move both trees are published: the live
`stac-collection.json` files stay the source, and this script derives the new ones from them.
Edit the live files, never the derived ones; the next run overwrites the derived ones.

    portolan-layout.py plan  OUT_DIR    # crawl, write the new files under OUT_DIR/<bucket>/<key>,
                                        # OUT_DIR/plan.tsv (old key, new key, type, moved) and
                                        # OUT_DIR/copies.tsv (AGENTS.md to copy into a moved node's folder)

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
STRUCTURAL = {"root", "parent", "child", "item", "collection"}
SHARED = re.compile(r"^(?P<name>.+?)-stac(?:-collection)?\.json$")


def key_of(url: str) -> str:
    if not url.startswith(NRP):
        raise ValueError(f"not an NRP url: {url}")
    return url[len(NRP):]


def fetch(url: str) -> dict:
    remote = os.environ.get("RCLONE_REMOTE")
    cmd = (["rclone", "cat", f"{remote}:{key_of(url)}", "--retries", "5", "--low-level-retries", "10"]
           if remote else ["curl", "-sf4", "--retry", "5", "--retry-all-errors", url])
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"cannot read {url}: {r.stderr.decode()[-300:]}")
    return json.loads(r.stdout)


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


def plan(out_dir: str) -> int:
    docs = crawl()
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
        path = os.path.join(out_dir, key_of(new))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(transform(doc, old, new, mapping), f, indent=2, ensure_ascii=False)
            f.write("\n")
        moved = posixpath.dirname(old) != posixpath.dirname(new)
        rows.append(f"{key_of(old)}\t{key_of(new)}\t{doc.get('type')}\t{'moved' if moved else ''}")
        if moved:
            copies.append(f"{posixpath.dirname(key_of(old))}/AGENTS.md\t{posixpath.dirname(key_of(new))}/AGENTS.md")
    with open(os.path.join(out_dir, "plan.tsv"), "w") as f:
        f.write("\n".join(sorted(rows)) + "\n")
    with open(os.path.join(out_dir, "copies.tsv"), "w") as f:
        f.write("".join(c + "\n" for c in sorted(copies)))
    print(f"{len(rows)} nodes; {sum(r.endswith('moved') for r in rows)} move into their own folder")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "plan":
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(plan(sys.argv[2]))
