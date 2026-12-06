"""Tests for ExchangeExecutionEngine and PostgreSQL persistence."""

from decimal import Decimal

from sqlalchemy import select

from minifix.db.models import Execution, Order, OrderStateTransition
from minifix.db.session import DatabaseManager
from minifix.domain.enums import ExecType, OrderRole, OrderSide, OrderStatus, OrderType
from minifix.domain.execution_engine import ExchangeExecutionEngine
from minifix.domain.schemas import CancelOrderRequest, CancelRejectEvent, NewOrderRequest


def _make_engine(db_manager: DatabaseManager) -> ExchangeExecutionEngine:
    return ExchangeExecutionEngine(
        db_manager=db_manager,
        liquidity={"RELIANCE": 500, "TCS": 0},
        market_prices={"RELIANCE": 1250.0, "TCS": 3800.0},
    )


def test_full_execution_and_persistence(db_manager: DatabaseManager) -> None:
    engine = _make_engine(db_manager)
    req = NewOrderRequest(
        cl_ord_id="ORD-FULL-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("100"),
        limit_price=Decimal("1250"),
    )
    events = engine.process_new_order(req)
    assert len(events) == 2
    assert events[0].exec_type == ExecType.NEW
    assert events[1].exec_type == ExecType.FILL
    assert events[1].ord_status == OrderStatus.FILLED
    assert events[1].cum_qty == Decimal("100")
    assert events[1].leaves_qty == Decimal("0")
    assert engine.get_liquidity("RELIANCE") == Decimal("400")

    with db_manager.session() as db:
        order = db.scalar(select(Order).where(Order.cl_ord_id == "ORD-FULL-1"))
        assert order is not None
        assert order.status == OrderStatus.FILLED.value
        assert order.filled_quantity == Decimal("100")
        execs = db.scalars(select(Execution).where(Execution.order_id == order.id)).all()
        assert len(execs) == 2
        transitions = db.scalars(
            select(OrderStateTransition).where(OrderStateTransition.order_id == order.id)
        ).all()
        assert [t.to_status for t in transitions] == ["PENDING_NEW", "NEW", "FILLED"]


def test_partial_execution_then_cancel(db_manager: DatabaseManager) -> None:
    engine = _make_engine(db_manager)
    req = NewOrderRequest(
        cl_ord_id="ORD-PART-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("700"),
        limit_price=Decimal("1250"),
    )
    events = engine.process_new_order(req)
    assert len(events) == 2
    assert events[1].exec_type == ExecType.PARTIAL_FILL
    assert events[1].ord_status == OrderStatus.PARTIALLY_FILLED
    assert events[1].last_qty == Decimal("500")
    assert events[1].leaves_qty == Decimal("200")
    assert engine.get_liquidity("RELIANCE") == Decimal("0")

    cancel_res = engine.process_cancel_request(
        CancelOrderRequest(
            cl_ord_id="CXL-1",
            orig_cl_ord_id="ORD-PART-1",
            symbol="RELIANCE",
            side=OrderSide.BUY,
        )
    )
    assert not isinstance(cancel_res, CancelRejectEvent)
    assert cancel_res.exec_type == ExecType.CANCELED
    assert cancel_res.ord_status == OrderStatus.CANCELED
    assert cancel_res.cum_qty == Decimal("500")


def test_invalid_orders_rejected(db_manager: DatabaseManager) -> None:
    engine = _make_engine(db_manager)

    # Unknown symbol
    ev1 = engine.process_new_order(
        NewOrderRequest(
            cl_ord_id="ORD-BAD-SYM",
            symbol="UNKNOWN",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("10"),
            limit_price=Decimal("100"),
        )
    )
    assert ev1[0].ord_status == OrderStatus.REJECTED

    # Invalid quantity
    ev2 = engine.process_new_order(
        NewOrderRequest(
            cl_ord_id="ORD-BAD-QTY",
            symbol="RELIANCE",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("-5"),
            limit_price=Decimal("1250"),
        )
    )
    assert ev2[0].ord_status == OrderStatus.REJECTED

    # Insufficient liquidity (TCS=0)
    ev3 = engine.process_new_order(
        NewOrderRequest(
            cl_ord_id="ORD-NO-LIQ",
            symbol="TCS",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=Decimal("10"),
            limit_price=Decimal("3800"),
        )
    )
    assert ev3[0].ord_status == OrderStatus.REJECTED


def test_duplicate_cl_ord_id_idempotency(db_manager: DatabaseManager) -> None:
    engine = _make_engine(db_manager)
    req = NewOrderRequest(
        cl_ord_id="ORD-DUP-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("100"),
        limit_price=Decimal("1250"),
    )
    first = engine.process_new_order(req)
    second = engine.process_new_order(req)
    assert [e.exec_id for e in first] == [e.exec_id for e in second]
    # Liquidity only decremented once
    assert engine.get_liquidity("RELIANCE") == Decimal("400")

    with db_manager.session() as db:
        orders = db.scalars(
            select(Order).where(Order.role == OrderRole.EXCHANGE, Order.cl_ord_id == "ORD-DUP-1")
        ).all()
        assert len(orders) == 1
