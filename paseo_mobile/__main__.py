"""python -m paseo_mobile"""

from __future__ import annotations

import argparse
import os
import signal
import sys

from .app import BoardState, serve
from .brand import display_name, load_brand
from .settings import LOCAL_ENV_FILE, from_env


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "seat-token":
        from .seats import seat_token_cli
        return seat_token_cli(argv[1:])

    parser = argparse.ArgumentParser(description="Snowrabbit.inc — an orchestrator board: agents manage agents, the owner sees only what the escalation rules let through")
    parser.add_argument("--bind", help="Bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, help="Port (default 8787)")
    parser.add_argument("--workbench", help="Path to Product Studio workbench root")
    parser.add_argument("--config", help="Path to harness-agents.json")
    parser.add_argument("--dry-run", action="store_true", help="Do not actually send/stop/write decisions")
    parser.add_argument("--demo", action="store_true", help="Run on a built-in sample company (no agent runtime needed, localhost only)")
    args = parser.parse_args(argv)
    if args.demo:
        return run_demo(port=args.port or 8787)

    overrides = {
        "BIND": args.bind,
        "PORT": str(args.port) if args.port else None,
        "WORKBENCH_ROOT": args.workbench,
        "HARNESS_CONFIG": args.config,
    }
    settings = from_env(overrides, env_file=LOCAL_ENV_FILE)
    if args.dry_run:
        settings.dry_run_actions = True
    try:
        settings.validate()
    except ValueError as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 2

    server = serve(settings)
    state = server.board_state
    state.reports.start()  # completion reports (paseo ls every few seconds)

    def shutdown(*_):
        state.reports.stop()
        try:
            state.close()
        finally:
            server.shutdown()

    signal.signal(signal.SIGINT, shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, shutdown)

    mode = "ローカルdaemon" if not settings.paseo_host else "リレー経由"
    auth = "認証オフ（ループバック専用）" if settings.auth_off else "パスワード認証あり"
    print(f"{display_name(load_brand())} http://{settings.bind}:{settings.port}/  （{mode} / {auth}）")
    try:
        server.serve_forever()
    finally:
        state.close()
    return 0


def demo_settings(port: int = 8787):
    """Localhost, no password, the shipped example chart, nothing written to disk."""
    from .orgchart import EXAMPLE_CHART
    from .settings import APP_ROOT, Settings

    return Settings(
        bind="127.0.0.1",
        port=port,
        auth_off=True,
        org_chart_path=APP_ROOT / "config" / EXAMPLE_CHART,
        reports_path=None,
        directbox_ledger_path=None,
        directbox_tray_path=None,
        escalation_log_path=None,
    )


def run_demo(port: int = 8787) -> int:
    from .demo import DemoCli

    settings = demo_settings(port)
    state = BoardState(settings, cli=DemoCli())
    server = serve(settings, state=state)
    state.reports.start()
    print(f"{display_name(load_brand())} demo  http://{settings.bind}:{server.server_address[1]}/  (sample company, nothing leaves this process; Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.reports.stop()
        state.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
