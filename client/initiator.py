"""Run the MiniFIX Trading Client (FIX 4.4 Initiator): python -m client.initiator."""

from __future__ import annotations

import logging
import signal
import sys
import time

from minifix.client.initiator_app import build_initiator
from minifix.config import get_settings
from minifix.db.init_db import init_db
from minifix.db.session import get_db_manager
from minifix.logging_config import setup_logging

logger = logging.getLogger(__name__)


def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)

    settings.fix_store_dir.mkdir(parents=True, exist_ok=True)
    settings.fix_log_dir.mkdir(parents=True, exist_ok=True)

    db_manager = get_db_manager()
    init_db(db_manager)

    initiator, app = build_initiator(
        cfg_path=settings.fix_initiator_cfg,
        db_manager=db_manager,
    )

    running = True

    def _handle_signal(signum: int, _frame: object) -> None:
        nonlocal running
        logger.info("Shutdown signal received", extra={"signal": signum})
        running = False

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info(
        "Starting MiniFIX Client Initiator",
        extra={"cfg": str(settings.fix_initiator_cfg)},
    )
    initiator.start()
    try:
        while running:
            app.process_pending_commands()
            time.sleep(0.1)
    finally:
        logger.info("Stopping MiniFIX Client Initiator")
        initiator.stop()
        db_manager.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
