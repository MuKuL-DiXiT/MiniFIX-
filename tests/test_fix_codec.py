"""Tests for QuickFIX 4.4 message codec round-trips."""

from decimal import Decimal

from minifix.domain.enums import ExecType, OrderSide, OrderStatus, OrderType, TimeInForce
from minifix.domain.schemas import (
    CancelOrderRequest,
    CancelRejectEvent,
    ExecutionEvent,
    NewOrderRequest,
)
from minifix.fix.codec import (
    build_execution_report,
    build_new_order_single,
    build_order_cancel_reject,
    build_order_cancel_request,
    get_msg_type,
    parse_execution_report,
    parse_new_order_single,
    parse_order_cancel_reject,
    parse_order_cancel_request,
)


def test_new_order_single_roundtrip() -> None:
    req = NewOrderRequest(
        cl_ord_id="ORD-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=Decimal("100"),
        limit_price=Decimal("1250"),
        time_in_force=TimeInForce.DAY,
    )
    msg = build_new_order_single(req)
    assert get_msg_type(msg) == "D"
    parsed = parse_new_order_single(msg)
    assert parsed == req


def test_order_cancel_request_roundtrip() -> None:
    req = CancelOrderRequest(
        cl_ord_id="CXL-1",
        orig_cl_ord_id="ORD-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_id="EX-123",
    )
    msg = build_order_cancel_request(req)
    assert get_msg_type(msg) == "F"
    parsed = parse_order_cancel_request(msg)
    assert parsed == req


def test_execution_report_roundtrip() -> None:
    ev = ExecutionEvent(
        exec_id="EXEC-1",
        exchange_order_id="EX-1",
        cl_ord_id="ORD-1",
        symbol="RELIANCE",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        time_in_force=TimeInForce.DAY,
        order_qty=Decimal("100"),
        limit_price=Decimal("1250"),
        exec_type=ExecType.FILL,
        ord_status=OrderStatus.FILLED,
        last_qty=Decimal("100"),
        last_px=Decimal("1250"),
        cum_qty=Decimal("100"),
        leaves_qty=Decimal("0"),
        avg_px=Decimal("1250"),
        text="Order fully filled",
    )
    msg = build_execution_report(ev)
    assert get_msg_type(msg) == "8"
    parsed = parse_execution_report(msg)
    assert parsed == ev


def test_order_cancel_reject_roundtrip() -> None:
    ev = CancelRejectEvent(
        cl_ord_id="CXL-1",
        orig_cl_ord_id="ORD-1",
        exchange_order_id="EX-1",
        ord_status=OrderStatus.FILLED,
        cxl_rej_reason=0,
        text="Too late to cancel",
    )
    msg = build_order_cancel_reject(ev)
    assert get_msg_type(msg) == "9"
    parsed = parse_order_cancel_reject(msg)
    assert parsed == ev
