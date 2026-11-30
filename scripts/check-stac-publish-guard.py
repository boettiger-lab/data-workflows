#!/usr/bin/env python3
"""Flag catalog files that upload a STAC collection without stac-publish-guard.py.

A job that uploads a collection built from JSON it carries (a ConfigMap, a gen_stac.py run)
replaces whatever is live, and undoes every catalog-wide change made since that JSON was
written: default styles (#881), the column dictionary and rel pmtiles links (#890), asset-key
renames. scripts/stac-publish-guard.py keeps what can be kept and refuses the rest.

The rule: a catalog file that writes a STAC node (`collection.json`, `catalog.json`) to NRP
must either

  * run the guard (mention `stac-publish-guard`), or
  * say why it does not need to:

        # STAC-PUBLISH-GUARD: not needed: <reason>

    The usual reason is that the job reads the live collection and edits it in place, so
    nothing added since is lost (the audit fix jobs, the coral-reef-watch extent updates).

Portolan names (#1060): a changed file that writes the old name `stac-collection.json` is
refused too. Publish `collection.json` / `catalog.json`; the old names are generated from them
for apps that still read them. The job that generates them declares

        # PORTOLAN-OLD-NAME: <reason>

A file counts as a writer when it mentions one of those names and uploads a local file with
`rclone copyto`/`copy` (source not `nrp:`) or `rclone rcat`, in shell or as a Python argument
list. That is deliberately broad; a false positive costs one declaration line.

Ratchets like check-generated-manifests.py: with --base, only the catalog files the PR
changes are checked. --all lists every undeclared writer. Exit 0 clean, 1 otherwise.
"""
import pathlib
import re
import subprocess
import sys

UPLOAD = re.compile(
    r"""rclone\s+(?:copyto|copy)\s+(?:--?\S+\s+)*(?!["']?nrp:)["']?[^\s"'-]"""   # local source
    r"""|rclone\s+rcat\s"""
    r"""|\[\s*['"]rclone['"]\s*,\s*['"](?:copyto|copy)['"]\s*,\s*(?!f?['"]nrp:)"""
    r"""|\[\s*['"]rclone['"]\s*,\s*['"]rcat['"]""")
NODE = re.compile(r"(?:collection|catalog)\.json")
OLD_NAME = "stac-collection.json"
OLD_DECLARED = re.compile(r"#\s*PORTOLAN-OLD-NAME:\s*\S")
GUARDED = re.compile(r"stac-publish-guard")
DECLARED = re.compile(r"#\s*STAC-PUBLISH-GUARD:\s*not needed:\s*\S")
SUFFIXES = {".yaml", ".yml", ".sh", ".py"}


def is_unguarded_writer(text: str) -> bool:
    return (bool(NODE.search(text)) and bool(UPLOAD.search(text))
            and not GUARDED.search(text) and not DECLARED.search(text))


def writes_old_name(text: str) -> bool:
    return OLD_NAME in text and bool(UPLOAD.search(text)) and not OLD_DECLARED.search(text)


def changed(base: str) -> list[pathlib.Path]:
    out = subprocess.run(["git", "diff", "--name-only", "--diff-filter=AMR", f"{base}...HEAD"],
                         capture_output=True, text=True, check=True).stdout
    return [pathlib.Path(p) for p in out.split() if p.startswith("catalog/")]


def main(argv: list[str]) -> int:
    if argv[1:3] and argv[1] == "--base":
        paths = changed(argv[2])
    elif argv[1:] == ["--all"]:
        paths = sorted(pathlib.Path("catalog").rglob("*"))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    files = [(p, p.read_text(errors="replace")) for p in paths
             if p.suffix in SUFFIXES and p.is_file()]
    bad = [p for p, t in files if is_unguarded_writer(t)]
    old = [p for p, t in files if writes_old_name(t)]
    for p in bad:
        print(f"{p}: uploads a STAC node without stac-publish-guard.py. Guard it "
              f"(see the script's docstring), or add `# STAC-PUBLISH-GUARD: not needed: "
              f"<reason>` if it reads the live collection and edits it in place.")
    for p in old:
        print(f"{p}: names stac-collection.json in a job that uploads. Read and write the "
              f"Portolan file instead, collection.json or catalog.json (#1060); the old name is "
              f"generated from it.")
    bad = sorted(set(bad) | set(old))
    if not bad:
        print(f"ok: {len(paths)} catalog file(s) checked")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
