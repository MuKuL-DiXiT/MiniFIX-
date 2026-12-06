"""QuickFIX Initiator application for the MiniFIX Trading Client."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

import quickfix as fix
from sqlalchemy import or_, select

from minifix.db.models import ClientCommand, Execution, Order, OrderStateTransition
from minifix.db.session import DatabaseManager
from minifix.domain.enums import OrderRole, OrderSide, OrderStatus
from minifix.domain.execution_engine import generate_cl_ord_id
from minifix.domain.schemas import CancelOrderRequest, NewOrderRequest
from minifix.domain.state_machine import (
    CANCELABLE_STATUSES,
    InvalidOrderTransitionError,
    validate_transition,
)
from minifix.fix.codec import (
    build_new_order_single,
    build_order_cancel_request,
    format_fix_message,
    get_msg_type,
    get_seq_num,
    parse_execution_report,
    parse_order_cancel_reject,
)
from minifix.fix.persistence import FixPersistence

logger = logging.getLogger(__name__)


class ClientInitiatorApp(fix.Application):
    """QuickFIX Application implementing the Trading Client."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        super().__init__()
        self._db = db_manager
        self._persistence = FixPersistence(db_manager, role="INITIATOR")
        self._lock = threading.Lock()
        self.session_id: fix.SessionID | None = None
        self.logged_on = threading.Event()

    def onCreate(self, sessionID: fix.SessionID) -> None:
        self.session_id = sessionID
        logger.info("Client session created", extra={"session_id": sessionID.toString()})
        self._persistence.upsert_session(sessionID, status="CREATED")

    def onLogon(self, sessionID: fix.SessionID) -> None:
        self.session_id = sessionID
        self.logged_on.set()
        logger.info("Client session logged on", extra={"session_id": sessionID.toString()})
        self._persistence.upsert_session(sessionID, status="LOGGED_ON", connected=True)

    def onLogout(self, sessionID: fix.SessionID) -> None:
        self.logged_on.clear()
        logger.info("Client session logged out", extra={"session_id": sessionID.toString()})
        self._persistence.upsert_session(sessionID, status="LOGGED_OUT", connected=False)

    def toAdmin(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.debug(
            "Client -> Admin",
            extra={"session_id": sessionID.toString(), "msg_type": msg_type, "seq": seq},
        )
        self._persistence.log_message(sessionID, "OUTBOUND", message)

    def fromAdmin(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.debug(
            "Client <- Admin",
            extra={"session_id": sessionID.toString(), "msg_type": msg_type, "seq": seq},
        )
        self._persistence.log_message(sessionID, "INBOUND", message)
        if msg_type in {"A", "5", "2", "4", "3"}:
            status = "LOGGED_ON" if self.logged_on.is_set() else "DISCONNECTED"
            self._persistence.upsert_session(sessionID, status=status)

    def toApp(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.info(
            "Client -> App",
            extra={
                "session_id": sessionID.toString(),
                "msg_type": msg_type,
                "seq": seq,
                "fix_msg": format_fix_message(message),
            },
        )
        self._persistence.log_message(sessionID, "OUTBOUND", message)

    def fromApp(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.info(
            "Client <- App",
            extra={
                "session_id": sessionID.toString(),
                "msg_type": msg_type,
                "seq": seq,
                "fix_msg": format_fix_message(message),
            },
        )
        self._persistence.log_message(sessionID, "INBOUND", message)

        if msg_type == fix.MsgType_ExecutionReport:
            self._handle_execution_report(message)
        elif msg_type == fix.MsgType_OrderCancelReject:
            self._handle_cancel_reject(message)
        else:
            logger.warning(
                "Unsupported application MsgType received by client",
                extra={"msg_type": msg_type},
            )
            raise fix.UnsupportedMessageType()

        self._persistence.upsert_session(sessionID, status="LOGGED_ON")

    def is_logged_on(self) -> bool:
        return self.logged_on.is_set() and self.session_id is not None

    def submit_order(self, req: NewOrderRequest) -> str:
        """Persist client-side order and send NewOrderSingle over FIX."""
        if not self.is_logged_on() or self.session_id is None:
            raise RuntimeError("FIX session is not logged on")

        with self._lock:
            with self._db.session() as db:
                existing = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.CLIENT,
                        Order.cl_ord_id == req.cl_ord_id,
                    )
                )
                if existing is not None:
                    raise ValueError(f"Duplicate client order ID: {req.cl_ord_id}")

                order = Order(
                    role=OrderRole.CLIENT,
                    cl_ord_id=req.cl_ord_id,
                    symbol=req.symbol,
                    side=req.side.value,
                    order_type=req.order_type.value,
                    time_in_force=req.time_in_force.value,
                    quantity=req.quantity,
                    limit_price=req.limit_price,
                    status=OrderStatus.NEW.value,
                )
                db.add(order)
                db.flush()
                db.add(
                    OrderStateTransition(
                        order_id=order.id,
                        from_status=None,
                        to_status=OrderStatus.NEW.value,
                        reason="Created by client",
                    )
                )
                validate_transition(order.status, OrderStatus.PENDING_NEW)
                order.status = OrderStatus.PENDING_NEW.value
                db.add(
                    OrderStateTransition(
                        order_id=order.id,
                        from_status=OrderStatus.NEW.value,
                        to_status=OrderStatus.PENDING_NEW.value,
                        reason="Sending NewOrderSingle",
                    )
                )

            msg = build_new_order_single(req)
            fix.Session.sendToTarget(msg, self.session_id)
            logger.info(
                "Client submitted NewOrderSingle",
                extra={"cl_ord_id": req.cl_ord_id, "symbol": req.symbol, "qty": str(req.quantity)},
            )
            return req.cl_ord_id

    def cancel_order(self, order_identifier: str) -> str:
        """Transition client order to PENDING_CANCEL and send OrderCancelRequest."""
        if not self.is_logged_on() or self.session_id is None:
            raise RuntimeError("FIX session is not logged on")

        cancel_cl_ord_id = f"CXL-{generate_cl_ord_id()}"
        with self._lock:
            with self._db.session() as db:
                order = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.CLIENT,
                        or_(
                            Order.cl_ord_id == order_identifier,
                            Order.exchange_order_id == order_identifier,
                        ),
                    )
                )
                if order is None:
                    raise ValueError(f"Client order not found: {order_identifier}")

                current_status = OrderStatus(order.status)
                if current_status not in CANCELABLE_STATUSES:
                    raise InvalidOrderTransitionError(current_status, OrderStatus.PENDING_CANCEL)

                validate_transition(current_status, OrderStatus.PENDING_CANCEL)
                order.status = OrderStatus.PENDING_CANCEL.value
                db.add(
                    OrderStateTransition(
                        order_id=order.id,
                        from_status=current_status.value,
                        to_status=OrderStatus.PENDING_CANCEL.value,
                        reason=f"Cancel requested ({cancel_cl_ord_id})",
                    )
                )
                cancel_req = CancelOrderRequest(
                    cl_ord_id=cancel_cl_ord_id,
                    orig_cl_ord_id=order.cl_ord_id,
                    symbol=order.symbol,
                    side=OrderSide(order.side),
                    order_id=order.exchange_order_id,
                )

            msg = build_order_cancel_request(cancel_req)
            fix.Session.sendToTarget(msg, self.session_id)
            logger.info(
                "Client submitted OrderCancelRequest",
                extra={"orig_cl_ord_id": cancel_req.orig_cl_ord_id, "cancel_cl_ord_id": cancel_cl_ord_id},
            )
            return cancel_cl_ord_id

    def process_pending_commands(self) -> int:
        """Poll and execute pending CLI commands from PostgreSQL."""
        if not self.is_logged_on():
            return 0

        processed = 0
        with self._db.session() as db:
            commands = db.scalars(
                select(ClientCommand)
                .where(ClientCommand.status == "PENDING")
                .order_by(ClientCommand.id.asc())
                .with_for_update(skip_locked=True)
            ).all()
            for cmd in commands:
                cmd.status = "PROCESSING"
                db.flush()
                try:
                    payload = json.loads(cmd.payload)
                    if cmd.command_type == "SUBMIT_ORDER":
                        req = NewOrderRequest(**payload)
                        self.submit_order(req)
                    elif cmd.command_type == "CANCEL_ORDER":
                        self.cancel_order(payload["order_id"])
                    else:
                        raise ValueError(f"Unknown command_type: {cmd.command_type}")
                    cmd.status = "SENT"
                except Exception as exc:
                    logger.warning(
                        "Failed to execute client command",
                        extra={"command_id": cmd.id, "error": str(exc)},
                    )
                    cmd.status = "FAILED"
                    cmd.error_message = str(exc)[:255]
                cmd.processed_at = datetime.now(timezone.utc)
                processed += 1
        return processed

    def _handle_execution_report(self, message: fix.Message) -> None:
        event = parse_execution_report(message)
        with self._lock:
            with self._db.session() as db:
                dup = db.scalar(
                    select(Execution).where(
                        Execution.role == OrderRole.CLIENT,
                        Execution.exec_id == event.exec_id,
                    )
                )
                if dup is not None:
                    logger.warning(
                        "Duplicate ExecutionReport ignored on client",
                        extra={"exec_id": event.exec_id, "cl_ord_id": event.cl_ord_id},
                    )
                    return

                lookup_ids = [i for i in (event.orig_cl_ord_id, event.cl_ord_id) if i]
                order = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.CLIENT,
                        Order.cl_ord_id.in_(lookup_ids),
                    )
                )
                if order is None:
                    logger.warning(
                        "ExecutionReport for unknown client order",
                        extra={"cl_ord_id": event.cl_ord_id, "exec_id": event.exec_id},
                    )
                    return

                order.exchange_order_id = event.exchange_order_id
                order.filled_quantity = event.cum_qty
                order.avg_px = event.avg_px
                if event.ord_status == OrderStatus.REJECTED and event.text:
                    order.reject_reason = event.text

                if order.status != event.ord_status.value:
                    from_status = order.status
                    try:
                        validate_transition(from_status, event.ord_status)
                        order.status = event.ord_status.value
                        db.add(
                            OrderStateTransition(
                                order_id=order.id,
                                from_status=from_status,
                                to_status=event.ord_status.value,
                                reason=event.text or f"ExecutionReport {event.exec_type.value}",
                            )
                        )
                    except InvalidOrderTransitionError:
                        logger.warning(
                            "Out-of-order ExecutionReport transition ignored",
                            extra={
                                "cl_ord_id": order.cl_ord_id,
                                "from": from_status,
                                "to": event.ord_status.value,
                            },
                        )

                db.add(
                    Execution(
                        role=OrderRole.CLIENT,
                        exec_id=event.exec_id,
                        order_id=order.id,
                        exec_type=event.exec_type.value,
                        ord_status=event.ord_status.value,
                        last_qty=event.last_qty,
                        last_px=event.last_px,
                        cumulative_qty=event.cum_qty,
                        leaves_qty=event.leaves_qty,
                        text=event.text,
                    )
                )
                logger.info(
                    "Client processed ExecutionReport",
                    extra={
                        "cl_ord_id": order.cl_ord_id,
                        "exec_id": event.exec_id,
                        "exec_type": event.exec_type.value,
                        "ord_status": event.ord_status.value,
                        "cum_qty": str(event.cum_qty),
                    },
                )

    def _handle_cancel_reject(self, message: fix.Message) -> None:
        event = parse_order_cancel_reject(message)
        with self._lock:
            with self._db.session() as db:
                order = db.scalar(
                    select(Order).where(
                        Order.role == OrderRole.CLIENT,
                        Order.cl_ord_id == event.orig_cl_ord_id,
                    )
                )
                if order is None:
                    return
                if order.status == OrderStatus.PENDING_CANCEL.value:
                    from_status = order.status
                    target = event.ord_status
                    if target == OrderStatus.REJECTED:
                        target = OrderStatus.NEW
                    validate_transition(from_status, target)
                    order.status = target.value
                    order.reject_reason = event.text
                    db.add(
                        OrderStateTransition(
                            order_id=order.id,
                            from_status=from_status,
                            to_status=target.value,
                            reason=f"Cancel rejected: {event.text}",
                        )
                    )
                logger.warning(
                    "Client received OrderCancelReject",
                    extra={
                        "orig_cl_ord_id": event.orig_cl_ord_id,
                        "reason": event.text,
                    },
                )


def build_initiator(
    cfg_path: Path,
    db_manager: DatabaseManager,
) -> tuple[fix.SocketInitiator, ClientInitiatorApp]:
    """Create and wire a QuickFIX SocketInitiator without starting it."""
    settings = fix.SessionSettings(str(cfg_path))
    store_factory = fix.FileStoreFactory(settings)
    log_factory = fix.FileLogFactory(settings)
    app = ClientInitiatorApp(db_manager=db_manager)
    initiator = fix.SocketInitiator(app, store_factory, settings, log_factory)
    return initiator, app
