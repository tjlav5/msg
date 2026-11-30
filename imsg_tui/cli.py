"""CLI entry point for imsg-tui."""

from __future__ import annotations

import argparse

from imsg_tui.app import CURATED_THEMES, ImsgApp
from imsg_tui.client import CliImsgClient, DemoImsgClient, ImsgBackend


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="imsg-tui",
        description="A clean, Terminal.app-friendly TUI for macOS Messages via imsg.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run with built-in sample conversations (no Messages database access needed).",
    )
    parser.add_argument(
        "--theme",
        choices=CURATED_THEMES,
        default="textual-dark",
        help="Initial color theme (cycle anytime with Ctrl+T).",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional custom path to chat.db passed through to `imsg --db`.",
    )
    parser.add_argument(
        "--imsg-bin",
        default=None,
        help="Optional explicit path to the `imsg` binary.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    client: ImsgBackend = (
        DemoImsgClient()
        if args.demo
        else CliImsgClient(binary=args.imsg_bin, db_path=args.db)
    )
    app = ImsgApp(client=client, initial_theme=args.theme)
    app.run()


if __name__ == "__main__":
    main()
