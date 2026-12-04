#!/usr/bin/env python3
"""Release audit: find private names in the files a buyer would get.

The buyer edition (SnowRabbit Works) must not carry the owner's real name, pen
names, machine name, account handles or Paseo ids. This tool scans the shipping
set (everything except internal notes, tests and private art) and lists hits.

  python tools/release_audit.py            # list hits, exit 1 if any are new
  python tools/release_audit.py --strict   # exit 1 on any hit at all
  python tools/release_audit.py --json     # machine-readable
  python tools/release_audit.py --repo     # everything a public repository would contain
                                           # (tests, README and notes included; .gitignore honoured)

Known hits that still need code changes are listed in
tools/release_audit_known.json; the default mode fails only on hits outside it,
so new leaks are caught while the remaining ones are fixed one by one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
KNOWN_FILE = APP / "tools" / "release_audit_known.json"

# Markers are stored as code points so this file never matches itself.
_CODES = (
    (0x30E6, 0x30AD, 0x30C8),
    (0x900F, 0x77B3),
    (0x4F51, 0x6708),
    (0x30AF, 0x30EF, 0x30CE, 0x30A4, 0x30B7),
    (0x30E6, 0x30AD, 0x51AC),
    (0x58A8, 0x590F),
    (0x5897, 0x7530),
    (0x79, 0x75, 0x6B, 0x69, 0x74),
    (0x6B, 0x72, 0x6F, 0x69, 0x6E, 0x61, 0x74, 0x73, 0x75),
    (0x79, 0x75, 0x7A, 0x75, 0x6B, 0x69),
    (0x73, 0x75, 0x2D, 0x6D, 0x69, 0x2D, 0x6B, 0x61),
    (0x6D, 0x61, 0x73, 0x75, 0x64, 0x61),
    (0x77, 0x6B, 0x73, 0x5F),
    (0x73, 0x72, 0x76, 0x5F),
    (0x74, 0x61, 0x69, 0x6C, 0x38, 0x33, 0x30, 0x34, 0x35, 0x31),
)
MARKERS = tuple("".join(map(chr, c)) for c in _CODES)

# Not shipped to buyers: internal notes, tests, private character art.
# LICENSE names the publishing account on purpose (the copyright line).
EXCLUDE_PREFIXES = ("PROGRESS.md", "ACCEPTANCE.md", "README.md", "LICENSE", "tests/", "assets/avatars/")
KEEP_DOTFILES = {".gitignore"}
SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pyc", ".zip")


def marker_id(marker: str) -> str:
    """Stable, non-revealing label for a marker (its index)."""
    return "m%02d" % MARKERS.index(marker)


def _hidden(part: str) -> bool:
    return part == "__pycache__" or (part[:1] == "." and part not in KEEP_DOTFILES)


def local_only_files(root: Path = APP) -> set[str]:
    """Exact file paths listed in .gitignore (e.g. config/org-chart.json): your own copies, never shipped."""
    ignore = root / ".gitignore"
    if not ignore.is_file():
        return set()
    out = set()
    for raw in ignore.read_text(encoding="utf-8").splitlines():
        line = raw.strip().lstrip("/")
        if not line or line.startswith(("#", "!")) or line.endswith("/") or any(c in line for c in "*?["):
            continue
        out.add(line)
    return out


def _ignore_rules(root: Path) -> list[tuple[str, str]]:
    """(folder, pattern) from every .gitignore under root (nested ones apply to their folder)."""
    rules = []
    for ignore in sorted(root.rglob(".gitignore")):
        rel_dir = ignore.parent.relative_to(root).as_posix()
        if any(_hidden(p) for p in rel_dir.split("/") if p and p != "."):
            continue
        base = "" if rel_dir == "." else rel_dir + "/"
        for raw in ignore.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith(("#", "!")):
                rules.append((base, line))
    return rules


def _ignored(rel: str, rules: list[tuple[str, str]]) -> bool:
    import fnmatch
    for base, pattern in rules:
        if base and not rel.startswith(base):
            continue
        sub = rel[len(base):]
        anchored = pattern.startswith("/")
        pat = pattern.strip("/")
        parts = sub.split("/")
        if pattern.endswith("/"):
            # a folder: any folder on the path (or, anchored, the first one) matches
            folders = parts[:-1]
            if anchored:
                folders = folders[:1]
            if any(fnmatch.fnmatchcase(f, pat) for f in folders):
                return True
            continue
        if "/" in pat or anchored:
            if fnmatch.fnmatchcase(sub, pat):
                return True
        elif any(fnmatch.fnmatchcase(part, pat) for part in parts):
            return True
    return False


def repo_files(root: Path = APP) -> list[str]:
    """Files a public repository would contain: not ignored by any .gitignore, LICENSE aside."""
    rules = _ignore_rules(root)
    out = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(_hidden(p) for p in parts) or rel.endswith(SKIP_SUFFIXES) or rel == "LICENSE":
            continue
        if _ignored(rel, rules):
            continue
        out.append(rel)
    return out


def shipping_files(root: Path = APP) -> list[str]:
    local = local_only_files(root)
    out = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(_hidden(p) for p in parts):
            continue
        if rel.startswith(EXCLUDE_PREFIXES) or rel.endswith(SKIP_SUFFIXES) or rel in local:
            continue
        out.append(rel)
    return out


def scan(root: Path = APP, *, repo: bool = False) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for rel in (repo_files(root) if repo else shipping_files(root)):
        text = (root / rel).read_text(encoding="utf-8", errors="replace").lower()
        found = [marker_id(m) for m in MARKERS if m.lower() in text]
        if found:
            hits[rel] = found
    return hits


def load_known(path: Path = KNOWN_FILE) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("files", {})


def new_hits(hits: dict[str, list[str]], known: dict[str, list[str]]) -> dict[str, list[str]]:
    out = {}
    for rel, ids in hits.items():
        extra = [i for i in ids if i not in known.get(rel, [])]
        if extra:
            out[rel] = extra
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    repo = "--repo" in argv
    hits = scan(repo=repo)
    known = {} if repo else load_known()
    fresh = new_hits(hits, known)
    count = len(repo_files() if repo else shipping_files())
    label = "repository files" if repo else "shipping files"
    if "--json" in argv:
        print(json.dumps({"hits": hits, "new": fresh, "files": count, "scope": "repo" if repo else "shipping"}, indent=2))
    else:
        print("%s: %d, files with private names: %d, new: %d" % (label, count, len(hits), len(fresh)))
        for rel, ids in hits.items():
            flag = " NEW" if rel in fresh else ""
            print("  %s %s%s" % (rel, ",".join(ids), flag))
    if "--strict" in argv:
        return 1 if hits else 0
    return 1 if fresh else 0


if __name__ == "__main__":
    sys.exit(main())
