"""QuickFIX Acceptor application for the MiniFIX Exchange Simulator."""

from __future__ import annotations

import logging
from pathlib import Path

import quickfix as fix

from minifix.db.session import DatabaseManager
from minifix.domain.enums import OrderRole
from minifix.domain.execution_engine import ExchangeExecutionEngine
from minifix.domain.schemas import CancelRejectEvent, ExecutionEvent
from minifix.fix.codec import (
    build_execution_report,
    build_order_cancel_reject,
    format_fix_message,
    get_msg_type,
    get_seq_num,
    parse_new_order_single,
    parse_order_cancel_request,
)
from minifix.fix.persistence import FixPersistence

logger = logging.getLogger(__name__)


class ExchangeAcceptorApp(fix.Application):
    """QuickFIX Application implementing the Exchange Simulator."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        engine: ExchangeExecutionEngine,
    ) -> None:
        super().__init__()
        self._db = db_manager
        self._engine = engine
        self._persistence = FixPersistence(db_manager, role="ACCEPTOR")
        self.active_sessions: set[str] = set()

    def onCreate(self, sessionID: fix.SessionID) -> None:
        logger.info("Exchange session created", extra={"session_id": sessionID.toString()})
        self._persistence.upsert_session(sessionID, status="CREATED")

    def onLogon(self, sessionID: fix.SessionID) -> None:
        sid = sessionID.toString()
        self.active_sessions.add(sid)
        logger.info("Exchange session logged on", extra={"session_id": sid})
        self._persistence.upsert_session(sessionID, status="LOGGED_ON", connected=True)

    def onLogout(self, sessionID: fix.SessionID) -> None:
        sid = sessionID.toString()
        self.active_sessions.discard(sid)
        logger.info("Exchange session logged out", extra={"session_id": sid})
        self._persistence.upsert_session(sessionID, status="LOGGED_OUT", connected=False)

    def toAdmin(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.debug(
            "Exchange -> Admin",
            extra={
                "session_id": sessionID.toString(),
                "msg_type": msg_type,
                "seq": seq,
            },
        )
        self._persistence.log_message(sessionID, "OUTBOUND", message)

    def fromAdmin(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.debug(
            "Exchange <- Admin",
            extra={
                "session_id": sessionID.toString(),
                "msg_type": msg_type,
                "seq": seq,
            },
        )
        self._persistence.log_message(sessionID, "INBOUND", message)
        if msg_type in {"A", "5", "2", "4"}:
            status = "LOGGED_ON" if sessionID.toString() in self.active_sessions else "CREATED"
            self._persistence.upsert_session(sessionID, status=status)

    def toApp(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        msg_type = get_msg_type(message)
        seq = get_seq_num(message)
        logger.info(
            "Exchange -> App",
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
            "Exchange <- App",
            extra={
                "session_id": sessionID.toString(),
                "msg_type": msg_type,
                "seq": seq,
                "fix_msg": format_fix_message(message),
            },
        )
        self._persistence.log_message(sessionID, "INBOUND", message)

        if msg_type == fix.MsgType_NewOrderSingle:
            self._handle_new_order(message, sessionID)
        elif msg_type == fix.MsgType_OrderCancelRequest:
            self._handle_cancel_request(message, sessionID)
        else:
            logger.warning(
                "Unsupported application MsgType received",
                extra={"msg_type": msg_type, "session_id": sessionID.toString()},
            )
            raise fix.UnsupportedMessageType()

    def _handle_new_order(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        try:
            req = parse_new_order_single(message)
        except Exception as exc:
            logger.warning(
                "Malformed NewOrderSingle",
                extra={"error": str(exc), "session_id": sessionID.toString()},
            )
            raise fix.IncorrectTagValue() from exc

        events = self._engine.process_new_order(req)
        for event in events:
            er = build_execution_report(event)
            fix.Session.sendToTarget(er, sessionID)
        self._persistence.upsert_session(sessionID, status="LOGGED_ON")

    def _handle_cancel_request(self, message: fix.Message, sessionID: fix.SessionID) -> None:
        try:
            req = parse_order_cancel_request(message)
        except Exception as exc:
            logger.warning(
                "Malformed OrderCancelRequest",
                extra={"error": str(exc), "session_id": sessionID.toString()},
            )
            raise fix.IncorrectTagValue() from exc

        result = self._engine.process_cancel_request(req)
        if isinstance(result, ExecutionEvent):
            reply = build_execution_report(result)
        elif isinstance(result, CancelRejectEvent):
            reply = build_order_cancel_reject(result)
        else:  # pragma: no cover
            return
        fix.Session.sendToTarget(reply, sessionID)
        self._persistence.upsert_session(sessionID, status="LOGGED_ON")


def build_acceptor(
    cfg_path: Path,
    db_manager: DatabaseManager,
    liquidity: dict[str, int] | None = None,
    market_prices: dict[str, float] | None = None,
) -> tuple[fix.SocketAcceptor, ExchangeAcceptorApp, ExchangeExecutionEngine]:
    """Create and wire a QuickFIX SocketAcceptor without starting it."""
    settings = fix.SessionSettings(str(cfg_path))
    store_factory = fix.FileStoreFactory(settings)
    log_factory = fix.FileLogFactory(settings)
    engine = ExchangeExecutionEngine(
        db_manager=db_manager,
        liquidity=liquidity,
        market_prices=market_prices,
    )
    app = ExchangeAcceptorApp(db_manager=db_manager, engine=engine)
    acceptor = fix.SocketAcceptor(app, store_factory, settings, log_factory)
    return acceptor, app, engine
