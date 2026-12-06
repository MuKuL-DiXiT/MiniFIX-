"""Database initialization and schema migration helpers."""

from __future__ import annotations

import logging

from sqlalchemy import text

from minifix.db.models import Base
from minifix.db.session import DatabaseManager, get_db_manager

logger = logging.getLogger(__name__)


def init_db(db_manager: DatabaseManager | None = None) -> None:
    """Create all tables and indexes if they do not exist."""
    manager = db_manager or get_db_manager()
    logger.info("Initializing database schema")
    Base.metadata.create_all(bind=manager.engine)
    with manager.session() as session:
        session.execute(text("SELECT 1"))
    logger.info("Database schema initialized successfully")


def drop_db(db_manager: DatabaseManager | None = None) -> None:
    """Drop all tables (used in test teardown)."""
    manager = db_manager or get_db_manager()
    Base.metadata.drop_all(bind=manager.engine)
