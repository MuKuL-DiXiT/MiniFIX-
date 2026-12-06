"""PostgreSQL persistence helpers for FIX sessions and FIX messages."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import quickfix as fix
from sqlalchemy import select

from minifix.db.models import FixMessage, FixSession
from minifix.db.session import DatabaseManager
from minifix.fix.codec import format_fix_message, get_msg_type, get_seq_num

logger = logging.getLogger(__name__)


class FixPersistence:
    """Persists FIX session state and inbound/outbound FIX messages."""

    def __init__(self, db_manager: DatabaseManager, role: str) -> None:
        self._db = db_manager
        self._role = role

    def upsert_session(
        self,
        session_id: fix.SessionID,
        status: str,
        connected: bool | None = None,
    ) -> None:
        """Create or update a FixSession row with current QuickFIX sequence numbers."""
        sid_str = f"{self._role}:{session_id.toString()}"
        sender = session_id.getSenderCompID().getValue()
        target = session_id.getTargetCompID().getValue()

        incoming_seq = 1
        outgoing_seq = 1
        qf_session = fix.Session.lookupSession(session_id)
        if qf_session is not None:
            incoming_seq = qf_session.getExpectedTargetNum()
            outgoing_seq = qf_session.getExpectedSenderNum()

        now = datetime.now(timezone.utc)
        try:
            with self._db.session() as db:
                row = db.scalar(
                    select(FixSession).where(FixSession.session_id == sid_str)
                )
                if row is None:
                    row = FixSession(
                        session_id=sid_str,
                        role=self._role,
                        sender_comp_id=sender,
                        target_comp_id=target,
                        status=status,
                        incoming_seq_num=incoming_seq,
                        outgoing_seq_num=outgoing_seq,
                        connected_at=now if connected is True else None,
                        disconnected_at=now if connected is False else None,
                    )
                    db.add(row)
                else:
                    row.status = status
                    row.incoming_seq_num = incoming_seq
                    row.outgoing_seq_num = outgoing_seq
                    if connected is True:
                        row.connected_at = now
                    elif connected is False:
                        row.disconnected_at = now
        except Exception:
            logger.exception(
                "Failed to persist FIX session state",
                extra={"session_id": sid_str, "status": status},
            )

    def log_message(
        self,
        session_id: fix.SessionID,
        direction: str,
        msg: fix.Message,
    ) -> None:
        """Persist a FIX message (admin or app) to fix_messages."""
        sid_str = f"{self._role}:{session_id.toString()}"
        msg_type = get_msg_type(msg)
        seq_num = get_seq_num(msg)
        body = format_fix_message(msg)

        try:
            with self._db.session() as db:
                db.add(
                    FixMessage(
                        session_id=sid_str,
                        direction=direction,
                        msg_type=msg_type,
                        sequence_number=seq_num,
                        message_body=body,
                    )
                )
        except Exception:
            logger.exception(
                "Failed to persist FIX message",
                extra={"session_id": sid_str, "direction": direction, "msg_type": msg_type},
            )
