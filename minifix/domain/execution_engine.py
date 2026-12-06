"""Deterministic mock exchange execution engine with PostgreSQL persistence."""

from __future__ import annotations

import logging
import threading
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from minifix.db.models import Execution, Order, OrderStateTransition
from minifix.db.session import DatabaseManager
from minifix.domain.enums import (
    ExecType,
    OrderRole,
    OrderSide,
    OrderStatus,
    OrderType,
)
from minifix.domain.schemas import (
    CancelOrderRequest,
    CancelRejectEvent,
    ExecutionEvent,
    NewOrderRequest,
)
from minifix.domain.state_machine import CANCELABLE_STATUSES, validate_transition

logger = logging.getLogger(__name__)


def generate_exchange_order_id() -> str:
    """Generate a unique exchange OrderID."""
    return f"EX-{uuid.uuid4().hex[:12].upper()}"


def generate_exec_id() -> str:
    """Generate a unique ExecID."""
    return f"EXEC-{uuid.uuid4().hex[:12].upper()}"


def generate_cl_ord_id() -> str:
    """Generate a unique ClOrdID."""
    return f"ORD-{uuid.uuid4().hex[:10].upper()}"


class ExchangeExecutionEngine:
    """Deterministic exchange simulator handling validation, fills, and cancellations."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        liquidity: dict[str, int] | None = None,
        market_prices: dict[str, float] | None = None,
    ) -> None:
        self._db = db_manager
        self._lock = threading.Lock()
        self._liquidity: dict[str, Decimal] = {
            k.upper(): Decimal(str(v)) for k, v in (liquidity or {}).items()
        }
        self._market_prices: dict[str, Decimal] = {
            k.upper(): Decimal(str(v)) for k, v in (market_prices or {}).items()
        }

    def get_liquidity(self, symbol: str) -> Decimal:
        """Return currently available simulated liquidity for a symbol."""
        with self._lock:
            return self._liquidity.get(symbol.upper(), Decimal("0"))

    def set_liquidity(self, symbol: str, qty: int | Decimal) -> None:
        """Update simulated liquidity for a symbol (useful in tests)."""
        with self._lock:
            self._liquidity[symbol.upper()] = Decimal(str(qty))

    def process_new_order(self, req: NewOrderRequest) -> list[ExecutionEvent]:
        """Validate, persist, and deterministically execute a NewOrderSingle.

        Idempotency: if an EXCHANGE order with the same cl_ord_id already exists,
        return its previously recorded ExecutionEvents without creating a duplicate order.
        """
        with self._lock:
            with self._db.session() as db:
                existing = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.EXCHANGE,
                        Order.cl_ord_id == req.cl_ord_id,
                    )
                )
                if existing is not None:
                    logger.warning(
                        "Duplicate ClOrdID received on exchange; returning idempotent replay",
                        extra={"cl_ord_id": req.cl_ord_id, "exchange_order_id": existing.exchange_order_id},
                    )
                    return self._load_execution_events(db, existing)

                exchange_order_id = generate_exchange_order_id()
                rejection_reason = self._validate_order(req)

                if rejection_reason is not None:
                    order = self._create_order(
                        db=db,
                        req=req,
                        exchange_order_id=exchange_order_id,
                        status=OrderStatus.REJECTED,
                        reject_reason=rejection_reason,
                    )
                    event = self._record_execution(
                        db=db,
                        order=order,
                        exec_type=ExecType.REJECTED,
                        ord_status=OrderStatus.REJECTED,
                        last_qty=Decimal("0"),
                        last_px=Decimal("0"),
                        cum_qty=Decimal("0"),
                        leaves_qty=Decimal("0"),
                        text=rejection_reason,
                    )
                    logger.info(
                        "Exchange rejected order",
                        extra={
                            "cl_ord_id": req.cl_ord_id,
                            "symbol": req.symbol,
                            "reason": rejection_reason,
                        },
                    )
                    return [event]

                # Valid order: transition PENDING_NEW -> NEW
                order = self._create_order(
                    db=db,
                    req=req,
                    exchange_order_id=exchange_order_id,
                    status=OrderStatus.PENDING_NEW,
                )
                self._transition_order(
                    db, order, OrderStatus.NEW, reason="Accepted by exchange"
                )
                events: list[ExecutionEvent] = [
                    self._record_execution(
                        db=db,
                        order=order,
                        exec_type=ExecType.NEW,
                        ord_status=OrderStatus.NEW,
                        last_qty=Decimal("0"),
                        last_px=Decimal("0"),
                        cum_qty=Decimal("0"),
                        leaves_qty=order.quantity,
                        text="Order accepted",
                    )
                ]

                fill_qty, fill_px = self._determine_fill(req)
                if fill_qty > Decimal("0"):
                    self._liquidity[req.symbol] = self._liquidity.get(req.symbol, Decimal("0")) - fill_qty
                    order.filled_quantity = fill_qty
                    order.avg_px = fill_px
                    leaves = order.quantity - fill_qty
                    if leaves == Decimal("0"):
                        target_status = OrderStatus.FILLED
                        exec_type = ExecType.FILL
                        text = "Order fully filled"
                    else:
                        target_status = OrderStatus.PARTIALLY_FILLED
                        exec_type = ExecType.PARTIAL_FILL
                        text = f"Partial fill: {fill_qty} of {order.quantity}"

                    self._transition_order(db, order, target_status, reason=text)
                    events.append(
                        self._record_execution(
                            db=db,
                            order=order,
                            exec_type=exec_type,
                            ord_status=target_status,
                            last_qty=fill_qty,
                            last_px=fill_px,
                            cum_qty=fill_qty,
                            leaves_qty=leaves,
                            text=text,
                        )
                    )

                logger.info(
                    "Exchange processed new order",
                    extra={
                        "cl_ord_id": req.cl_ord_id,
                        "exchange_order_id": exchange_order_id,
                        "symbol": req.symbol,
                        "status": order.status,
                        "filled_qty": str(order.filled_quantity),
                    },
                )
                return events

    def process_cancel_request(
        self, req: CancelOrderRequest
    ) -> ExecutionEvent | CancelRejectEvent:
        """Process an OrderCancelRequest against an existing exchange order."""
        with self._lock:
            with self._db.session() as db:
                order = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.EXCHANGE,
                        Order.cl_ord_id == req.orig_cl_ord_id,
                    )
                )
                if order is None:
                    logger.warning(
                        "Cancel rejected: unknown OrigClOrdID",
                        extra={"orig_cl_ord_id": req.orig_cl_ord_id, "cl_ord_id": req.cl_ord_id},
                    )
                    return CancelRejectEvent(
                        cl_ord_id=req.cl_ord_id,
                        orig_cl_ord_id=req.orig_cl_ord_id,
                        exchange_order_id=req.order_id or "UNKNOWN",
                        ord_status=OrderStatus.REJECTED,
                        cxl_rej_reason=1,  # Unknown order
                        text=f"Unknown order: {req.orig_cl_ord_id}",
                    )

                current_status = OrderStatus(order.status)
                if current_status not in CANCELABLE_STATUSES:
                    logger.warning(
                        "Cancel rejected: order not cancelable",
                        extra={
                            "orig_cl_ord_id": req.orig_cl_ord_id,
                            "status": current_status.value,
                        },
                    )
                    return CancelRejectEvent(
                        cl_ord_id=req.cl_ord_id,
                        orig_cl_ord_id=req.orig_cl_ord_id,
                        exchange_order_id=order.exchange_order_id or "UNKNOWN",
                        ord_status=current_status,
                        cxl_rej_reason=0,  # Too late to cancel
                        text=f"Cannot cancel order in status {current_status.value}",
                    )

                self._transition_order(
                    db, order, OrderStatus.PENDING_CANCEL, reason=f"Cancel requested ({req.cl_ord_id})"
                )
                self._transition_order(
                    db, order, OrderStatus.CANCELED, reason=f"Canceled by {req.cl_ord_id}"
                )
                leaves = order.quantity - order.filled_quantity
                event = self._record_execution(
                    db=db,
                    order=order,
                    exec_type=ExecType.CANCELED,
                    ord_status=OrderStatus.CANCELED,
                    last_qty=Decimal("0"),
                    last_px=Decimal("0"),
                    cum_qty=order.filled_quantity,
                    leaves_qty=Decimal("0"),
                    text=f"Order canceled (unfilled {leaves})",
                    orig_cl_ord_id=req.orig_cl_ord_id,
                    report_cl_ord_id=req.cl_ord_id,
                )
                logger.info(
                    "Exchange canceled order",
                    extra={
                        "orig_cl_ord_id": req.orig_cl_ord_id,
                        "exchange_order_id": order.exchange_order_id,
                    },
                )
                return event

    def _validate_order(self, req: NewOrderRequest) -> str | None:
        if req.symbol not in self._market_prices:
            return f"Invalid or unsupported symbol: {req.symbol}"
        if req.quantity <= Decimal("0"):
            return f"Invalid quantity: {req.quantity}"
        if req.order_type == OrderType.LIMIT:
            if req.limit_price is None or req.limit_price <= Decimal("0"):
                return f"Invalid limit price for LIMIT order: {req.limit_price}"
        available = self._liquidity.get(req.symbol, Decimal("0"))
        if available <= Decimal("0"):
            return f"Insufficient liquidity for {req.symbol}"
        if req.time_in_force == "FOK" and available < req.quantity:
            return f"Insufficient liquidity for FOK order ({available} < {req.quantity})"
        return None

    def _determine_fill(self, req: NewOrderRequest) -> tuple[Decimal, Decimal]:
        available = self._liquidity.get(req.symbol, Decimal("0"))
        market_px = self._market_prices[req.symbol]

        if req.order_type == OrderType.MARKET:
            fill_qty = min(req.quantity, available)
            return fill_qty, market_px

        assert req.limit_price is not None
        is_marketable = (
            req.side == OrderSide.BUY and req.limit_price >= market_px
        ) or (req.side == OrderSide.SELL and req.limit_price <= market_px)

        if not is_marketable:
            # Passive limit order rests on the book (status stays NEW)
            return Decimal("0"), Decimal("0")

        fill_qty = min(req.quantity, available)
        return fill_qty, req.limit_price

    def _create_order(
        self,
        db: Session,
        req: NewOrderRequest,
        exchange_order_id: str,
        status: OrderStatus,
        reject_reason: str | None = None,
    ) -> Order:
        validate_transition(None, status)
        order = Order(
            role=OrderRole.EXCHANGE,
            cl_ord_id=req.cl_ord_id,
            exchange_order_id=exchange_order_id,
            symbol=req.symbol,
            side=req.side.value,
            order_type=req.order_type.value,
            time_in_force=req.time_in_force.value,
            quantity=req.quantity,
            limit_price=req.limit_price,
            filled_quantity=Decimal("0"),
            avg_px=Decimal("0"),
            status=status.value,
            reject_reason=reject_reason,
        )
        db.add(order)
        db.flush()
        db.add(
            OrderStateTransition(
                order_id=order.id,
                from_status=None,
                to_status=status.value,
                reason=reject_reason or "Order received",
            )
        )
        return order

    def _transition_order(
        self,
        db: Session,
        order: Order,
        to_status: OrderStatus,
        reason: str,
    ) -> None:
        from_status = order.status
        validate_transition(from_status, to_status)
        order.status = to_status.value
        db.add(
            OrderStateTransition(
                order_id=order.id,
                from_status=from_status,
                to_status=to_status.value,
                reason=reason,
            )
        )

    def _record_execution(
        self,
        db: Session,
        order: Order,
        exec_type: ExecType,
        ord_status: OrderStatus,
        last_qty: Decimal,
        last_px: Decimal,
        cum_qty: Decimal,
        leaves_qty: Decimal,
        text: str | None,
        orig_cl_ord_id: str | None = None,
        report_cl_ord_id: str | None = None,
    ) -> ExecutionEvent:
        exec_id = generate_exec_id()
        db.add(
            Execution(
                role=OrderRole.EXCHANGE,
                exec_id=exec_id,
                order_id=order.id,
                exec_type=exec_type.value,
                ord_status=ord_status.value,
                last_qty=last_qty,
                last_px=last_px,
                cumulative_qty=cum_qty,
                leaves_qty=leaves_qty,
                text=text,
            )
        )
        db.flush()
        return ExecutionEvent(
            exec_id=exec_id,
            exchange_order_id=order.exchange_order_id or "",
            cl_ord_id=report_cl_ord_id or order.cl_ord_id,
            orig_cl_ord_id=orig_cl_ord_id,
            symbol=order.symbol,
            side=OrderSide(order.side),
            order_type=OrderType(order.order_type),
            time_in_force=order.time_in_force,
            order_qty=order.quantity,
            limit_price=order.limit_price,
            exec_type=exec_type,
            ord_status=ord_status,
            last_qty=last_qty,
            last_px=last_px,
            cum_qty=cum_qty,
            leaves_qty=leaves_qty,
            avg_px=order.avg_px,
            text=text,
        )

    def _load_execution_events(self, db: Session, order: Order) -> list[ExecutionEvent]:
        execs = db.scalars(
            select(Execution)
            .where(Execution.order_id == order.id)
            .order_by(Execution.id.asc())
        ).all()
        return [
            ExecutionEvent(
                exec_id=ex.exec_id,
                exchange_order_id=order.exchange_order_id or "",
                cl_ord_id=order.cl_ord_id,
                symbol=order.symbol,
                side=OrderSide(order.side),
                order_type=OrderType(order.order_type),
                time_in_force=order.time_in_force,
                order_qty=order.quantity,
                limit_price=order.limit_price,
                exec_type=ExecType(ex.exec_type),
                ord_status=OrderStatus(ex.ord_status),
                last_qty=ex.last_qty,
                last_px=ex.last_px,
                cum_qty=ex.cumulative_qty,
                leaves_qty=ex.leaves_qty,
                avg_px=order.avg_px,
                text=ex.text,
            )
            for ex in execs
        ]
