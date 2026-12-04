"""CLI entrypoint for running the Signal Lists bot and built-in Web UI."""

from __future__ import annotations

import asyncio
import logging
import sys

from bot.app import run_service
from bot.config import BotConfig


def main() -> None:
    """Load configuration, configure logging, and run the bot + Web UI."""
    try:
        config = BotConfig.from_env()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    try:
        asyncio.run(run_service(config))
    except KeyboardInterrupt:
        logging.getLogger(__name__).info("Shutting down Signal Lists service.")


if __name__ == "__main__":
    main()
