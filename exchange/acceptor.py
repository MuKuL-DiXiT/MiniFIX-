"""Run the MiniFIX Exchange Simulator (FIX 4.4 Acceptor): python -m exchange.acceptor."""

from __future__ import annotations

import logging
import signal
import sys
import time

from minifix.config import get_settings
from minifix.db.init_db import init_db
from minifix.db.session import get_db_manager
from minifix.exchange.acceptor_app import build_acceptor
from minifix.logging_config import setup_logging

logger = logging.getLogger(__name__)


def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)

    settings.fix_store_dir.mkdir(parents=True, exist_ok=True)
    settings.fix_log_dir.mkdir(parents=True, exist_ok=True)

    db_manager = get_db_manager()
    init_db(db_manager)

    acceptor, _app, _engine = build_acceptor(
        cfg_path=settings.fix_acceptor_cfg,
        db_manager=db_manager,
        liquidity=settings.exchange_liquidity,
        market_prices=settings.exchange_market_prices,
    )

    running = True

    def _handle_signal(signum: int, _frame: object) -> None:
        nonlocal running
        logger.info("Shutdown signal received", extra={"signal": signum})
        running = False

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info(
        "Starting MiniFIX Exchange Acceptor",
        extra={"cfg": str(settings.fix_acceptor_cfg)},
    )
    acceptor.start()
    try:
        while running:
            time.sleep(0.5)
    finally:
        logger.info("Stopping MiniFIX Exchange Acceptor")
        acceptor.stop()
        db_manager.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
