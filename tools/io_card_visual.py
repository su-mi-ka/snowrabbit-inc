#!/usr/bin/env python3
"""Phone-width visual check of the Io card (Windows, Microsoft Edge + Pillow).

Builds a throwaway page that uses public/styles.css and the same markup
renderIo() produces (one card per health state, with a very long job kind),
screenshots it with headless Edge with the page pinned to 390 px, and checks the pixels:
each health colour appears as a solid left edge, and nothing spills past
the right edge of a phone screen. Writes only to a temp folder.

Usage:  python tools/io_card_visual.py [--keep out.png]
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
EDGE_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)
COLOURS = {"ok": (0x3D, 0xBA, 0x8B), "attention": (0xE0, 0x5C, 0x5C),
           "stale": (0xE0, 0xB1, 0x4A), "not_found": (0x8A, 0x80, 0x78)}
WIDTH, HEIGHT = 390, 844  # phone layout box
# Headless Edge on Windows will not lay out narrower than about 492 px, so the
# window is wider and taller (keeps a phone-like aspect for the max-aspect-ratio
# media query) and the page itself is pinned to WIDTH; anything right of WIDTH
# in the screenshot is spill.
WINDOW = (520, 1160)
LONG_KIND = "publishweeklynewslettertoeverysubscriberlistandarchiveallissues"  # no break points


def find_edge() -> str | None:
    for p in EDGE_PATHS:
        if os.path.isfile(p):
            return p
    return None


def card(health: str) -> str:
    return (
        '<div class="card io-card io-%s"><div class="name">io-%s <span class="badge">%s</span></div>'
        '<div class="kv"><dt>Needs attention</dt><dd>1</dd><dt>Counts</dt><dd>queued: 1 / failed: 1</dd></div>'
        '<div class="job-row"><span>bbbbbbbb %s</span><span class="badge">failed</span></div></div>'
    ) % (health, health, health, LONG_KIND)


def page() -> str:
    css = (APP_DIR / "public" / "styles.css").as_uri()
    cards = "".join(card(h) for h in COLOURS)
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<link rel="stylesheet" href="%s"><style>html,body{width:%dpx;margin:0}</style></head><body><div class="section"><h2>Io</h2>%s</div></body></html>') % (css, WIDTH, cards)


def longest_run(img, colour) -> int:
    px = img.load()
    best = 0
    for x in range(img.width):
        run = 0
        for y in range(img.height):
            if px[x, y][:3] == colour:
                run += 1
                best = max(best, run)
            else:
                run = 0
    return best


def run(keep: str | None = None) -> list[tuple[str, bool]]:
    from PIL import Image  # imported here so the module loads without Pillow

    edge = find_edge()
    if not edge:
        return [("Microsoft Edge found", False)]
    results: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / "io_card.html"
        html.write_text(page(), encoding="utf-8")
        shot = Path(tmp) / "io_card.png"
        subprocess.run([edge, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=1", "--user-data-dir=" + str(Path(tmp) / "profile"),
                        "--window-size=%d,%d" % WINDOW, "--screenshot=" + str(shot), html.as_uri()],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        results.append(("screenshot taken", shot.is_file()))
        if not shot.is_file():
            return results
        img = Image.open(shot).convert("RGB")
        if keep:
            img.save(keep)
        results.append(("screenshot covers the phone width", img.width > WIDTH))
        phone = img.crop((0, 0, WIDTH, min(HEIGHT, img.height)))
        for health, colour in COLOURS.items():
            results.append(("%s colour on the card edge" % health, longest_run(phone, colour) >= 40))
        px = img.load()
        spill = {px[x, y] for x in range(WIDTH, img.width) for y in range(0, img.height, 2)}
        results.append(("nothing spills past the %d px phone edge" % WIDTH, len(spill) == 1))
    return results


def main() -> int:
    keep = sys.argv[sys.argv.index("--keep") + 1] if "--keep" in sys.argv else None
    results = run(keep)
    for name, ok in results:
        print(("PASS " if ok else "FAIL ") + name)
    passed = bool(results) and all(ok for _, ok in results)
    print("ALL PASS" if passed else "SOME FAILED")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
