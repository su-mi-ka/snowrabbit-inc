#!/usr/bin/env python3
"""Run only the test modules related to files that changed.

During iteration:  python tools/test_changed.py
Before delivery:   python tools/test_changed.py --all
                   (or: python -m unittest discover -s tests -v)

Change detection uses `git diff` when this tree is a git work tree,
otherwise files newer than tools/.test-changed-stamp (mtime).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAMP = Path(__file__).resolve().parent / ".test-changed-stamp"
TESTS = ROOT / "tests"

# Source path (posix, relative to repo root) -> test module names.
# More specific prefixes should appear before broad directory rules.
MAP = [
    ("tools/test_changed.py", ["tests.test_test_changed"]),
    ("tests/test_", "SELF"),  # a changed test file runs itself
    ("ACCEPTANCE.md", ["tests.test_acceptance", "tests.test_login"]),
    ("public/", ["tests.test_acceptance", "tests.test_io_card_ui", "tests.test_io_card_visual", "tests.test_i18n_parity", "tests.test_manifest", "tests.test_login"]),
    ("paseo_mobile/cli.py", ["tests.test_cli", "tests.test_cli_send_windows", "tests.test_logs_text", "tests.test_acceptance"]),
    ("paseo_mobile/settings.py", ["tests.test_cli", "tests.test_acceptance", "tests.test_api", "tests.test_login"]),
    ("paseo_mobile/app.py", ["tests.test_api", "tests.test_logs_text", "tests.test_acceptance", "tests.test_io_api", "tests.test_io_smoke", "tests.test_manifest", "tests.test_login"]),
    ("paseo_mobile/handoff.py", ["tests.test_orgchart", "tests.test_api"]),
    ("paseo_mobile/orgchart.py", ["tests.test_orgchart", "tests.test_api", "tests.test_grokbot"]),
    ("paseo_mobile/seats.py", ["tests.test_grokbot"]),
    ("tools/grokinc_send.py", ["tests.test_grokbot"]),
    ("paseo_mobile/brand.py", ["tests.test_brand"]),
    ("paseo_mobile/decisions.py", ["tests.test_decisions", "tests.test_decisions_shared", "tests.test_api"]),
    ("paseo_mobile/harness.py", ["tests.test_harness"]),
    ("paseo_mobile/live_events.py", ["tests.test_live_events"]),
    ("paseo_mobile/normalize.py", ["tests.test_normalize", "tests.test_api"]),
    ("paseo_mobile/workbench_access.py", ["tests.test_api", "tests.test_decisions_shared"]),
    ("paseo_mobile/timefmt.py", ["tests.test_normalize"]),
    ("config/org-chart.json", ["tests.test_orgchart", "tests.test_api", "tests.test_grokbot"]),
    ("config/harness-agents.json", ["tests.test_harness", "tests.test_api"]),
    ("config/brand.json", ["tests.test_brand", "tests.test_api"]),
    ("tools/snapshot.py", ["tests.test_api"]),
    ("paseo_mobile/io_bridge.py", ["tests.test_io_bridge", "tests.test_io_api", "tests.test_io_bundle_doc", "tests.test_io_smoke"]),
    ("tools/io_smoke.py", ["tests.test_io_smoke"]),
    ("tools/io_card_visual.py", ["tests.test_io_card_visual"]),
    ("docs/", ["tests.test_io_bundle_doc", "tests.test_readme_en"]),
    ("paseo_mobile/manifest.py", ["tests.test_manifest"]),
    ("tools/i18n_check.js", ["tests.test_i18n_parity"]),
    ("config/env.example", ["tests.test_readme_en", "tests.test_release_audit"]),
    ("tools/release_audit", ["tests.test_release_audit"]),
    ("start.cmd", ["tests.test_release_audit"]),
]


def _git_root() -> Path | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except FileNotFoundError:
        return None
    return None


def changed_via_git(git_root: Path) -> list[str]:
    rel = os.path.relpath(ROOT, git_root)
    cmds = [
        ["git", "diff", "--name-only", "--relative"],
        ["git", "diff", "--name-only", "--cached", "--relative"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    names: set[str] = set()
    for cmd in cmds:
        out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        if out.returncode != 0:
            continue
        for line in out.stdout.splitlines():
            line = line.strip().replace("\\", "/")
            if line:
                names.add(line)
    # If this app lives in apps/paseo-mobile inside a larger repo, also accept
    # paths prefixed with that relative dir.
    prefix = rel.replace("\\", "/").lstrip("./")
    if prefix and prefix != ".":
        trimmed = set()
        for name in names:
            if name.startswith(prefix + "/"):
                trimmed.add(name[len(prefix) + 1 :])
            else:
                trimmed.add(name)
        names = trimmed
    return sorted(names)


def changed_via_mtime(since: float) -> list[str]:
    names: list[str] = []
    skip_dir = {"__pycache__", ".git", "node_modules"}
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dir or part.startswith(".") for part in path.relative_to(ROOT).parts if part != ".gitignore"):
            # keep ACCEPTANCE.md etc; skip caches and stamp
            rel_parts = path.relative_to(ROOT).parts
            if any(p == "__pycache__" or p.endswith(".pyc") for p in rel_parts):
                continue
            if path.name == ".test-changed-stamp":
                continue
        if path.suffix in {".pyc", ".pyo"}:
            continue
        if path.stat().st_mtime > since:
            names.append(path.relative_to(ROOT).as_posix())
    return sorted(names)


def map_tests(changed: list[str]) -> list[str]:
    modules: set[str] = set()
    for name in changed:
        if name.startswith("tests/test_") and name.endswith(".py"):
            modules.add("tests." + Path(name).stem)
            continue
        for prefix, targets in MAP:
            if name == prefix or name.startswith(prefix):
                if targets == ["SELF"]:
                    continue
                modules.update(targets)
                break
    return sorted(modules)


def available_modules(mods: list[str]) -> list[str]:
    out = []
    for mod in mods:
        stem = mod.rsplit(".", 1)[-1]
        if (TESTS / f"{stem}.py").is_file():
            out.append(mod)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run tests for files that changed")
    parser.add_argument("--all", action="store_true", help="Run the full suite (use before delivery)")
    parser.add_argument("--list", action="store_true", help="Print selected modules and exit")
    parser.add_argument("--since", type=float, default=None, help="Unix mtime cutoff (mtime mode)")
    args = parser.parse_args(argv)

    os.chdir(ROOT)
    if args.all:
        selected = ["discover"]
        print("Running full test suite (delivery)")
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
        result = subprocess.run(cmd)
        if result.returncode == 0:
            STAMP.write_text(str(time.time()) + "\n", encoding="utf-8")
        return result.returncode

    git_root = _git_root()
    if git_root is not None:
        changed = changed_via_git(git_root)
        source = "git"
    else:
        if args.since is not None:
            since = args.since
        elif STAMP.is_file():
            since = STAMP.stat().st_mtime
        else:
            # First run with no stamp: consider files touched in the last 24h
            since = time.time() - 24 * 3600
        changed = changed_via_mtime(since)
        source = f"mtime>{since:.0f}"

    selected = available_modules(map_tests(changed))
    print(f"Changed files ({source}): {len(changed)}")
    for name in changed:
        print(f"  {name}")
    if not selected:
        print("No mapped test modules. Nothing to run. (Use --all before delivery.)")
        return 0
    print("Selected tests:")
    for mod in selected:
        print(f"  {mod}")
    if args.list:
        return 0
    cmd = [sys.executable, "-m", "unittest", *selected, "-v"]
    result = subprocess.run(cmd)
    if result.returncode == 0:
        STAMP.write_text(str(time.time()) + "\n", encoding="utf-8")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
