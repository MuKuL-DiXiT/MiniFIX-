"""SQLAlchemy engine and transaction management."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from minifix.config import get_settings


def _normalize_database_url(url: str) -> str:
    """Ensure SQLAlchemy uses the psycopg (v3) driver for postgres URLs."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class DatabaseManager:
    """Manages SQLAlchemy Engine and transactional Sessions."""

    def __init__(self, database_url: str) -> None:
        self.engine: Engine = create_engine(
            _normalize_database_url(database_url),
            pool_pre_ping=True,
            pool_recycle=300,
            pool_size=5,
            max_overflow=10,
            future=True,
        )
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Provide a transactional scope around a series of operations."""
        db_session = self._session_factory()
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def dispose(self) -> None:
        """Close all pooled database connections."""
        self.engine.dispose()


_default_manager: DatabaseManager | None = None


def get_db_manager(database_url: str | None = None) -> DatabaseManager:
    """Return a DatabaseManager (cached for the default URL)."""
    global _default_manager
    if database_url is not None:
        return DatabaseManager(database_url)
    if _default_manager is None:
        _default_manager = DatabaseManager(get_settings().database_url)
    return _default_manager
