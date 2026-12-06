"""MiniFIX Command-Line Interface."""

from __future__ import annotations

import argparse
import json
import sys
import time
from decimal import Decimal

from sqlalchemy import select

from minifix.db.init_db import init_db
from minifix.db.models import ClientCommand, Execution, FixMessage, FixSession, Order
from minifix.db.session import get_db_manager
from minifix.domain.enums import OrderRole, OrderSide, OrderType, TimeInForce
from minifix.domain.execution_engine import generate_cl_ord_id
from minifix.domain.schemas import NewOrderRequest


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    if not rows:
        print("(no records)")
        return
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))
    fmt = " | ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print("-+-".join("-" * w for w in widths))
    for row in rows:
        print(fmt.format(*row))


def _wait_for_command(command_id: int, timeout_sec: float = 5.0) -> ClientCommand | None:
    db_manager = get_db_manager()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        with db_manager.session() as db:
            cmd = db.get(ClientCommand, command_id)
            if cmd is not None and cmd.status in {"SENT", "FAILED"}:
                return cmd
        time.sleep(0.1)
    return None


def cmd_init_db(_args: argparse.Namespace) -> int:
    init_db()
    print("Database schema initialized.")
    return 0


def cmd_submit(args: argparse.Namespace) -> int:
    cl_ord_id = args.cl_ord_id or generate_cl_ord_id()
    req = NewOrderRequest(
        cl_ord_id=cl_ord_id,
        symbol=args.symbol,
        side=OrderSide(args.side.upper()),
        order_type=OrderType(args.type.upper()),
        quantity=Decimal(str(args.qty)),
        limit_price=Decimal(str(args.price)) if args.price is not None else None,
        time_in_force=TimeInForce(args.tif.upper()),
    )
    db_manager = get_db_manager()
    with db_manager.session() as db:
        cmd = ClientCommand(
            command_type="SUBMIT_ORDER",
            payload=req.model_dump_json(),
            status="PENDING",
        )
        db.add(cmd)
        db.flush()
        command_id = cmd.id

    print(f"Queued order {cl_ord_id} (command_id={command_id})")
    if not args.no_wait:
        result = _wait_for_command(command_id)
        if result is None:
            print("Timed out waiting for client.initiator to pick up command. Is it running?")
            return 1
        if result.status == "FAILED":
            print(f"Order submission failed: {result.error_message}")
            return 1
        time.sleep(0.3)
        with db_manager.session() as db:
            order = db.scalar(
                select(Order).where(
                    Order.role == OrderRole.CLIENT,
                    Order.cl_ord_id == cl_ord_id,
                )
            )
            if order is not None:
                print(
                    f"Order {order.cl_ord_id} -> status={order.status}, "
                    f"exchange_id={order.exchange_order_id}, "
                    f"filled={order.filled_quantity}/{order.quantity}"
                )
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    db_manager = get_db_manager()
    with db_manager.session() as db:
        cmd = ClientCommand(
            command_type="CANCEL_ORDER",
            payload=json.dumps({"order_id": args.order_id}),
            status="PENDING",
        )
        db.add(cmd)
        db.flush()
        command_id = cmd.id

    print(f"Queued cancel for {args.order_id} (command_id={command_id})")
    if not args.no_wait:
        result = _wait_for_command(command_id)
        if result is None:
            print("Timed out waiting for client.initiator to pick up command. Is it running?")
            return 1
        if result.status == "FAILED":
            print(f"Cancel failed: {result.error_message}")
            return 1
        time.sleep(0.3)
        with db_manager.session() as db:
            order = db.scalar(
                select(Order).where(
                    Order.role == OrderRole.CLIENT,
                    (Order.cl_ord_id == args.order_id) | (Order.exchange_order_id == args.order_id),
                )
            )
            if order is not None:
                print(f"Order {order.cl_ord_id} -> status={order.status}")
    return 0


def cmd_orders(args: argparse.Namespace) -> int:
    db_manager = get_db_manager()
    with db_manager.session() as db:
        stmt = select(Order).order_by(Order.id.desc())
        if args.role:
            stmt = stmt.where(Order.role == args.role.upper())
        orders = db.scalars(stmt.limit(args.limit)).all()

    rows = [
        [
            str(o.id),
            o.role,
            o.cl_ord_id,
            o.exchange_order_id or "-",
            o.symbol,
            o.side,
            o.order_type,
            f"{o.filled_quantity}/{o.quantity}",
            str(o.limit_price) if o.limit_price is not None else "MKT",
            o.status,
        ]
        for o in orders
    ]
    _print_table(
        ["ID", "ROLE", "CL_ORD_ID", "EX_ORD_ID", "SYMBOL", "SIDE", "TYPE", "FILLED/QTY", "PRICE", "STATUS"],
        rows,
    )
    return 0


def cmd_executions(args: argparse.Namespace) -> int:
    db_manager = get_db_manager()
    with db_manager.session() as db:
        stmt = select(Execution).order_by(Execution.id.desc())
        if args.role:
            stmt = stmt.where(Execution.role == args.role.upper())
        execs = db.scalars(stmt.limit(args.limit)).all()

    rows = [
        [
            str(e.id),
            e.role,
            e.exec_id,
            str(e.order_id),
            e.exec_type,
            e.ord_status,
            str(e.last_qty),
            str(e.last_px),
            str(e.cumulative_qty),
            str(e.leaves_qty),
            e.text or "",
        ]
        for e in execs
    ]
    _print_table(
        ["ID", "ROLE", "EXEC_ID", "ORD_ID", "EXEC_TYPE", "ORD_STATUS", "LAST_QTY", "LAST_PX", "CUM_QTY", "LEAVES", "TEXT"],
        rows,
    )
    return 0


def cmd_sessions(_args: argparse.Namespace) -> int:
    db_manager = get_db_manager()
    with db_manager.session() as db:
        sessions = db.scalars(select(FixSession).order_by(FixSession.id.asc())).all()

    rows = [
        [
            str(s.id),
            s.role,
            s.sender_comp_id,
            s.target_comp_id,
            s.status,
            str(s.incoming_seq_num),
            str(s.outgoing_seq_num),
            s.connected_at.isoformat() if s.connected_at else "-",
            s.disconnected_at.isoformat() if s.disconnected_at else "-",
        ]
        for s in sessions
    ]
    _print_table(
        ["ID", "ROLE", "SENDER", "TARGET", "STATUS", "IN_SEQ", "OUT_SEQ", "CONNECTED_AT", "DISCONNECTED_AT"],
        rows,
    )
    return 0


def cmd_messages(args: argparse.Namespace) -> int:
    db_manager = get_db_manager()
    with db_manager.session() as db:
        msgs = db.scalars(
            select(FixMessage).order_by(FixMessage.id.desc()).limit(args.limit)
        ).all()

    rows = [
        [
            str(m.id),
            m.session_id,
            m.direction,
            m.msg_type,
            str(m.sequence_number),
            m.message_body[:120],
        ]
        for m in msgs
    ]
    _print_table(["ID", "SESSION", "DIR", "TYPE", "SEQ", "BODY"], rows)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cli.py", description="MiniFIX Trading CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-db", help="Initialize PostgreSQL tables")
    p_init.set_defaults(func=cmd_init_db)

    p_submit = sub.add_parser("submit", help="Submit a new order")
    p_submit.add_argument("--symbol", required=True, help="Instrument symbol (e.g. RELIANCE)")
    p_submit.add_argument("--side", required=True, choices=["BUY", "SELL"], help="Order side")
    p_submit.add_argument("--qty", required=True, type=float, help="Order quantity")
    p_submit.add_argument("--type", required=True, choices=["MARKET", "LIMIT"], help="Order type")
    p_submit.add_argument("--price", type=float, default=None, help="Limit price")
    p_submit.add_argument("--tif", default="DAY", choices=["DAY", "GTC", "IOC", "FOK"], help="Time in force")
    p_submit.add_argument("--cl-ord-id", default=None, help="Optional custom ClOrdID")
    p_submit.add_argument("--no-wait", action="store_true", help="Do not wait for initiator execution")
    p_submit.set_defaults(func=cmd_submit)

    p_cancel = sub.add_parser("cancel", help="Cancel an existing order")
    p_cancel.add_argument("--order-id", required=True, help="ClOrdID or Exchange OrderID")
    p_cancel.add_argument("--no-wait", action="store_true", help="Do not wait for initiator execution")
    p_cancel.set_defaults(func=cmd_cancel)

    p_orders = sub.add_parser("orders", help="List persisted orders")
    p_orders.add_argument("--role", choices=["CLIENT", "EXCHANGE"], default=None)
    p_orders.add_argument("--limit", type=int, default=50)
    p_orders.set_defaults(func=cmd_orders)

    p_execs = sub.add_parser("executions", help="List persisted executions")
    p_execs.add_argument("--role", choices=["CLIENT", "EXCHANGE"], default=None)
    p_execs.add_argument("--limit", type=int, default=50)
    p_execs.set_defaults(func=cmd_executions)

    p_sessions = sub.add_parser("sessions", help="List FIX sessions")
    p_sessions.set_defaults(func=cmd_sessions)

    p_msgs = sub.add_parser("messages", help="List persisted FIX messages")
    p_msgs.add_argument("--limit", type=int, default=30)
    p_msgs.set_defaults(func=cmd_messages)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
