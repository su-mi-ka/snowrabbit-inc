#!/usr/bin/env python3
"""Send a grok.inc direct-box message as a seated Grok Bot.

Reads the seat token from ~/.config/grok-inc/seat-tokens.json (or
GROKINC_TOKEN_FILE). Never prints the token.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Allow running from the repo root without installing the package.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from paseo_mobile.seats import default_token_path, load_tokens  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a message through grok.inc as a Grok Bot seat")
    parser.add_argument("--from", dest="sender", default=os.environ.get("GROKINC_SEAT") or "io-system",
                        help="Sender seat id (default: GROKINC_SEAT or io-system)")
    parser.add_argument("--to", required=True, help="Destination seat id (e.g. fio)")
    parser.add_argument("--kind", default="報告", help="Message kind (default: 報告)")
    parser.add_argument("--body", default="", help="Message body")
    parser.add_argument("--body-file", help="Read body from this file")
    parser.add_argument("--url", default=os.environ.get("GROKINC_URL") or "http://127.0.0.1:8788",
                        help="grok.inc base URL (default GROKINC_URL or http://127.0.0.1:8788)")
    parser.add_argument("--token-file", default=os.environ.get("GROKINC_TOKEN_FILE"),
                        help="Token file (default ~/.config/grok-inc/seat-tokens.json)")
    args = parser.parse_args(argv)

    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    else:
        body = args.body
    if not body.strip():
        print("body is empty (use --body or --body-file)", file=sys.stderr)
        return 2

    path = Path(args.token_file).expanduser() if args.token_file else default_token_path()
    tokens = load_tokens(path)
    token = tokens.get(args.sender)
    if not token:
        print(f"no token for seat {args.sender} in {path}", file=sys.stderr)
        return 3

    payload = json.dumps({"to": args.to, "kind": args.kind, "body": body}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        args.url.rstrip("/") + "/api/agent/send",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        print(f"SEND_FAIL {exc.code}", file=sys.stderr)
        # Do not print tokens if the server echoed anything unexpected.
        if "Bearer" in detail or "token" in detail.lower():
            print("(server error; details omitted)", file=sys.stderr)
        else:
            print(detail[:500], file=sys.stderr)
        return 4
    except urllib.error.URLError as exc:
        print(f"SEND_FAIL {exc.reason}", file=sys.stderr)
        return 5

    print("OK", data.get("id") or "")
    print("FROM", data.get("from") or "")
    print("TO", data.get("to") or "")
    print("RELAY_TO_FIO", data.get("relayToFio"))
    for path in data.get("files") or []:
        print("FILE", path)
    return 0 if data.get("ok") else 6


if __name__ == "__main__":
    raise SystemExit(main())
