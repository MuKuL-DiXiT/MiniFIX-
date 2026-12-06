"""Pytest fixtures for MiniFIX unit and PostgreSQL/QuickFIX integration tests."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Iterator

import pytest

from minifix.config import get_settings
from minifix.db.init_db import drop_db, init_db
from minifix.db.session import DatabaseManager


def find_free_port() -> int:
    """Return an unused localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def db_manager() -> Iterator[DatabaseManager]:
    """Provide a clean PostgreSQL test database for each test."""
    settings = get_settings()
    manager = DatabaseManager(settings.test_database_url)
    drop_db(manager)
    init_db(manager)
    try:
        yield manager
    finally:
        drop_db(manager)
        manager.dispose()


def write_fix_configs(
    tmp_path: Path,
    port: int,
    reset_on_logon: str = "N",
) -> tuple[Path, Path]:
    """Write isolated QuickFIX acceptor and initiator config files for tests."""
    dd_path = Path("config/FIX44.xml").resolve()
    acc_store = tmp_path / "store" / "acceptor"
    acc_log = tmp_path / "log" / "acceptor"
    ini_store = tmp_path / "store" / "initiator"
    ini_log = tmp_path / "log" / "initiator"
    for p in (acc_store, acc_log, ini_store, ini_log):
        p.mkdir(parents=True, exist_ok=True)

    acceptor_cfg = tmp_path / "acceptor.cfg"
    acceptor_cfg.write_text(
        f"""[DEFAULT]
ConnectionType=acceptor
FileStorePath={acc_store}
FileLogPath={acc_log}
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary={dd_path}
ValidateFieldsOutOfOrder=Y
ValidateFieldsHaveValues=Y
ValidateUserDefinedFields=Y
PersistMessages=Y
ResetOnLogon={reset_on_logon}
ResetOnLogout=N
ResetOnDisconnect=N
HeartBtInt=30
SocketReuseAddress=Y

[SESSION]
BeginString=FIX.4.4
SenderCompID=EXCHANGE
TargetCompID=CLIENT_A
SocketAcceptPort={port}
"""
    )

    initiator_cfg = tmp_path / "initiator.cfg"
    initiator_cfg.write_text(
        f"""[DEFAULT]
ConnectionType=initiator
FileStorePath={ini_store}
FileLogPath={ini_log}
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary={dd_path}
ValidateFieldsOutOfOrder=Y
ValidateFieldsHaveValues=Y
ValidateUserDefinedFields=Y
PersistMessages=Y
ResetOnLogon={reset_on_logon}
ResetOnLogout=N
ResetOnDisconnect=N
ReconnectInterval=1
HeartBtInt=30

[SESSION]
BeginString=FIX.4.4
SenderCompID=CLIENT_A
TargetCompID=EXCHANGE
SocketConnectHost=127.0.0.1
SocketConnectPort={port}
"""
    )
    return acceptor_cfg, initiator_cfg
