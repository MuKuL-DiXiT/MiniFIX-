"""Pydantic schemas for order submission, cancellation, and execution results."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from minifix.domain.enums import ExecType, OrderSide, OrderStatus, OrderType, TimeInForce


class NewOrderRequest(BaseModel):
    """Inbound order request (from CLI or FIX NewOrderSingle)."""

    cl_ord_id: str = Field(..., min_length=1, max_length=64)
    symbol: str = Field(..., min_length=1, max_length=32)
    side: OrderSide
    order_type: OrderType
    quantity: Decimal
    limit_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.DAY

    @field_validator("symbol")
    @classmethod
    def _upper_symbol(cls, v: str) -> str:
        return v.strip().upper()


class CancelOrderRequest(BaseModel):
    """Inbound order cancellation request."""

    cl_ord_id: str = Field(..., min_length=1, max_length=64)
    orig_cl_ord_id: str = Field(..., min_length=1, max_length=64)
    symbol: str = Field(..., min_length=1, max_length=32)
    side: OrderSide
    order_id: str | None = None


class ExecutionEvent(BaseModel):
    """Represents a single ExecutionReport event emitted by the exchange engine."""

    exec_id: str
    exchange_order_id: str
    cl_ord_id: str
    orig_cl_ord_id: str | None = None
    symbol: str
    side: OrderSide
    order_type: OrderType
    time_in_force: TimeInForce
    order_qty: Decimal
    limit_price: Decimal | None = None
    exec_type: ExecType
    ord_status: OrderStatus
    last_qty: Decimal = Decimal("0")
    last_px: Decimal = Decimal("0")
    cum_qty: Decimal = Decimal("0")
    leaves_qty: Decimal = Decimal("0")
    avg_px: Decimal = Decimal("0")
    text: str | None = None


class CancelRejectEvent(BaseModel):
    """Represents an OrderCancelReject (MsgType=9) event emitted by the exchange."""

    cl_ord_id: str
    orig_cl_ord_id: str
    exchange_order_id: str
    ord_status: OrderStatus
    cxl_rej_response_to: str = "1"  # 1 = Order Cancel Request
    cxl_rej_reason: int = 0
    text: str
