"""End-to-end integration tests with real QuickFIX 4.4 SocketAcceptor/SocketInitiator and PostgreSQL."""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path
from typing import Callable

import quickfix as fix
from sqlalchemy import select

from minifix.client.initiator_app import build_initiator
from minifix.db.models import Execution, FixMessage, FixSession, Order
from minifix.db.session import DatabaseManager
from minifix.domain.enums import (
    ExecType,
    OrderRole,
    OrderSide,
    OrderStatus,
    OrderType,
    TimeInForce,
)
from minifix.domain.schemas import ExecutionEvent, NewOrderRequest
from minifix.exchange.acceptor_app import build_acceptor
from minifix.fix.codec import build_execution_report
from tests.conftest import find_free_port, write_fix_configs


def _wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("Condition not met within timeout")


def test_session_logon_logout_and_persistence(
    db_manager: DatabaseManager, tmp_path: Path
) -> None:
    port = find_free_port()
    acc_cfg, ini_cfg = write_fix_configs(tmp_path, port)

    acceptor, acc_app, _ = build_acceptor(acc_cfg, db_manager)
    initiator, ini_app = build_initiator(ini_cfg, db_manager)

    acceptor.start()
    initiator.start()
    try:
        _wait_until(lambda: ini_app.is_logged_on() and len(acc_app.active_sessions) == 1)
    finally:
        initiator.stop()
        acceptor.stop()

    with db_manager.session() as db:
        sessions = db.scalars(select(FixSession)).all()
        assert len(sessions) == 2
        roles = {s.role: s for s in sessions}
        assert "INITIATOR" in roles and "ACCEPTOR" in roles
        assert roles["INITIATOR"].connected_at is not None
        assert roles["INITIATOR"].disconnected_at is not None

        msg_types = {m.msg_type for m in db.scalars(select(FixMessage)).all()}
        assert "A" in msg_types  # Logon
        assert "5" in msg_types  # Logout


def test_e2e_order_full_execution_and_duplicate_prevention(
    db_manager: DatabaseManager, tmp_path: Path
) -> None:
    port = find_free_port()
    acc_cfg, ini_cfg = write_fix_configs(tmp_path, port)

    acceptor, acc_app, _ = build_acceptor(
        acc_cfg,
        db_manager,
        liquidity={"RELIANCE": 500},
        market_prices={"RELIANCE": 1250.0},
    )
    initiator, ini_app = build_initiator(ini_cfg, db_manager)

    acceptor.start()
    initiator.start()
    try:
        _wait_until(lambda: ini_app.is_logged_on() and len(acc_app.active_sessions) == 1)

        req = NewOrderRequest(
            cl_ord_id="ORD-E2E-1",
            symbol="RELIANCE",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("100"),
            limit_price=Decimal("1250"),
        )
        ini_app.submit_order(req)

        def _client_filled() -> bool:
            with db_manager.session() as db:
                o = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.CLIENT,
                        Order.cl_ord_id == "ORD-E2E-1",
                    )
                )
                return o is not None and o.status == OrderStatus.FILLED.value

        _wait_until(_client_filled)

        # Duplicate ClOrdID on client is rejected
        try:
            ini_app.submit_order(req)
            raise AssertionError("Expected ValueError for duplicate ClOrdID")
        except ValueError:
            pass

        # Replaying the exact same ExecutionReport to client.fromApp must not duplicate Execution
        with db_manager.session() as db:
            client_order = db.scalar(
                select(Order).where(Order.role == OrderRole.CLIENT, Order.cl_ord_id == "ORD-E2E-1")
            )
            assert client_order is not None
            first_exec = db.scalar(
                select(Execution).where(Execution.order_id == client_order.id)
            )
            assert first_exec is not None
            replay_ev = ExecutionEvent(
                exec_id=first_exec.exec_id,
                exchange_order_id=client_order.exchange_order_id or "EX-1",
                cl_ord_id="ORD-E2E-1",
                symbol="RELIANCE",
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                time_in_force=TimeInForce.DAY,
                order_qty=Decimal("100"),
                limit_price=Decimal("1250"),
                exec_type=ExecType(first_exec.exec_type),
                ord_status=OrderStatus(first_exec.ord_status),
                last_qty=first_exec.last_qty,
                last_px=first_exec.last_px,
                cum_qty=first_exec.cumulative_qty,
                leaves_qty=first_exec.leaves_qty,
            )
            assert ini_app.session_id is not None
            ini_app.fromApp(build_execution_report(replay_ev), ini_app.session_id)

        with db_manager.session() as db:
            client_execs = db.scalars(
                select(Execution).where(Execution.role == OrderRole.CLIENT)
            ).all()
            assert len(client_execs) == 2  # NEW + FILL, no duplicate
    finally:
        initiator.stop()
        acceptor.stop()


def test_e2e_partial_fill_cancel_and_rejection(
    db_manager: DatabaseManager, tmp_path: Path
) -> None:
    port = find_free_port()
    acc_cfg, ini_cfg = write_fix_configs(tmp_path, port)

    acceptor, acc_app, _ = build_acceptor(
        acc_cfg,
        db_manager,
        liquidity={"RELIANCE": 500},
        market_prices={"RELIANCE": 1250.0},
    )
    initiator, ini_app = build_initiator(ini_cfg, db_manager)

    acceptor.start()
    initiator.start()
    try:
        _wait_until(lambda: ini_app.is_logged_on() and len(acc_app.active_sessions) == 1)

        # 1. Partial fill (700 requested vs 500 available)
        ini_app.submit_order(
            NewOrderRequest(
                cl_ord_id="ORD-PARTIAL",
                symbol="RELIANCE",
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                quantity=Decimal("700"),
                limit_price=Decimal("1250"),
            )
        )
        _wait_until(
            lambda: _get_client_status(db_manager, "ORD-PARTIAL")
            == OrderStatus.PARTIALLY_FILLED.value
        )

        # 2. Cancel remaining 200
        ini_app.cancel_order("ORD-PARTIAL")
        _wait_until(
            lambda: _get_client_status(db_manager, "ORD-PARTIAL")
            == OrderStatus.CANCELED.value
        )

        # 3. Invalid symbol rejection
        ini_app.submit_order(
            NewOrderRequest(
                cl_ord_id="ORD-BADSYM",
                symbol="NOPE",
                side=OrderSide.SELL,
                order_type=OrderType.MARKET,
                quantity=Decimal("10"),
            )
        )
        _wait_until(
            lambda: _get_client_status(db_manager, "ORD-BADSYM")
            == OrderStatus.REJECTED.value
        )
    finally:
        initiator.stop()
        acceptor.stop()


def test_reconnection_preserves_sequence_numbers(
    db_manager: DatabaseManager, tmp_path: Path
) -> None:
    port = find_free_port()
    acc_cfg, ini_cfg = write_fix_configs(tmp_path, port, reset_on_logon="N")

    acceptor, acc_app, _ = build_acceptor(
        acc_cfg,
        db_manager,
        liquidity={"RELIANCE": 500},
        market_prices={"RELIANCE": 1250.0},
    )
    acceptor.start()
    try:
        # First connection
        initiator1, ini_app1 = build_initiator(ini_cfg, db_manager)
        initiator1.start()
        _wait_until(lambda: ini_app1.is_logged_on() and len(acc_app.active_sessions) == 1)
        ini_app1.submit_order(
            NewOrderRequest(
                cl_ord_id="ORD-CONN-1",
                symbol="RELIANCE",
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT,
                quantity=Decimal("50"),
                limit_price=Decimal("1250"),
            )
        )
        _wait_until(
            lambda: _get_client_status(db_manager, "ORD-CONN-1") == OrderStatus.FILLED.value
        )
        initiator1.stop()
        _wait_until(lambda: len(acc_app.active_sessions) == 0)
        del initiator1, ini_app1

        # Reconnect with a fresh Initiator instance using the same FileStore
        initiator2, ini_app2 = build_initiator(ini_cfg, db_manager)
        initiator2.start()
        try:
            _wait_until(lambda: ini_app2.is_logged_on() and len(acc_app.active_sessions) == 1)
            assert ini_app2.session_id is not None
            qf_session = fix.Session.lookupSession(ini_app2.session_id)
            assert qf_session is not None
            # Sequence numbers continued rather than resetting to 1
            assert qf_session.getExpectedSenderNum() > 2
            assert qf_session.getExpectedTargetNum() > 2

            ini_app2.submit_order(
                NewOrderRequest(
                    cl_ord_id="ORD-CONN-2",
                    symbol="RELIANCE",
                    side=OrderSide.BUY,
                    order_type=OrderType.LIMIT,
                    quantity=Decimal("50"),
                    limit_price=Decimal("1250"),
                )
            )
            _wait_until(
                lambda: _get_client_status(db_manager, "ORD-CONN-2") == OrderStatus.FILLED.value
            )
        finally:
            initiator2.stop()
    finally:
        acceptor.stop()


def _get_client_status(db_manager: DatabaseManager, cl_ord_id: str) -> str | None:
    with db_manager.session() as db:
        o = db.scalar(
            select(Order).where(
                Order.role == OrderRole.CLIENT,
                Order.cl_ord_id == cl_ord_id,
            )
        )
        return o.status if o is not None else None
