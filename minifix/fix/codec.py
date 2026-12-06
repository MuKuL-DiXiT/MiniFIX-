"""Pure QuickFIX 4.4 message builders and parsers (no business logic)."""

from __future__ import annotations

from decimal import Decimal

import quickfix as fix
import quickfix44 as fix44

from minifix.domain.enums import ExecType, OrderSide, OrderStatus, OrderType, TimeInForce
from minifix.domain.schemas import (
    CancelOrderRequest,
    CancelRejectEvent,
    ExecutionEvent,
    NewOrderRequest,
)

_SIDE_TO_FIX = {
    OrderSide.BUY: fix.Side_BUY,
    OrderSide.SELL: fix.Side_SELL,
}
_FIX_TO_SIDE = {v: k for k, v in _SIDE_TO_FIX.items()}

_ORD_TYPE_TO_FIX = {
    OrderType.MARKET: fix.OrdType_MARKET,
    OrderType.LIMIT: fix.OrdType_LIMIT,
}
_FIX_TO_ORD_TYPE = {v: k for k, v in _ORD_TYPE_TO_FIX.items()}

_TIF_TO_FIX = {
    TimeInForce.DAY: fix.TimeInForce_DAY,
    TimeInForce.GTC: fix.TimeInForce_GOOD_TILL_CANCEL,
    TimeInForce.IOC: fix.TimeInForce_IMMEDIATE_OR_CANCEL,
    TimeInForce.FOK: fix.TimeInForce_FILL_OR_KILL,
}
_FIX_TO_TIF = {v: k for k, v in _TIF_TO_FIX.items()}

_EXEC_TYPE_TO_FIX = {
    ExecType.NEW: fix.ExecType_NEW,
    ExecType.PARTIAL_FILL: fix.ExecType_TRADE,
    ExecType.FILL: fix.ExecType_TRADE,
    ExecType.CANCELED: fix.ExecType_CANCELED,
    ExecType.REJECTED: fix.ExecType_REJECTED,
}
_FIX_TO_EXEC_TYPE = {
    fix.ExecType_NEW: ExecType.NEW,
    fix.ExecType_PARTIAL_FILL: ExecType.PARTIAL_FILL,
    fix.ExecType_FILL: ExecType.FILL,
    fix.ExecType_CANCELED: ExecType.CANCELED,
    fix.ExecType_REJECTED: ExecType.REJECTED,
}

_ORD_STATUS_TO_FIX = {
    OrderStatus.NEW: fix.OrdStatus_NEW,
    OrderStatus.PENDING_NEW: fix.OrdStatus_PENDING_NEW,
    OrderStatus.PARTIALLY_FILLED: fix.OrdStatus_PARTIALLY_FILLED,
    OrderStatus.FILLED: fix.OrdStatus_FILLED,
    OrderStatus.PENDING_CANCEL: fix.OrdStatus_PENDING_CANCEL,
    OrderStatus.CANCELED: fix.OrdStatus_CANCELED,
    OrderStatus.REJECTED: fix.OrdStatus_REJECTED,
}
_FIX_TO_ORD_STATUS = {v: k for k, v in _ORD_STATUS_TO_FIX.items()}


def format_fix_message(msg: fix.Message) -> str:
    """Return a human-readable representation with SOH replaced by '|'."""
    return msg.toString().replace("\x01", "|")


def get_msg_type(msg: fix.Message) -> str:
    """Extract MsgType (tag 35) from message header."""
    field = fix.MsgType()
    msg.getHeader().getField(field)
    return field.getValue()


def get_seq_num(msg: fix.Message) -> int:
    """Extract MsgSeqNum (tag 34) from message header."""
    field = fix.MsgSeqNum()
    if msg.getHeader().isSetField(field):
        msg.getHeader().getField(field)
        return int(field.getValue())
    return 0


def _get_str(msg: fix.Message, field_obj: fix.StringField | fix.CharField) -> str:
    msg.getField(field_obj)
    return str(field_obj.getValue())


def _get_optional_str(msg: fix.Message, field_obj: fix.StringField | fix.CharField) -> str | None:
    if msg.isSetField(field_obj):
        msg.getField(field_obj)
        return str(field_obj.getValue())
    return None


def _get_decimal(msg: fix.Message, field_obj: fix.DoubleField) -> Decimal:
    msg.getField(field_obj)
    return Decimal(str(field_obj.getValue()))


def _get_optional_decimal(msg: fix.Message, field_obj: fix.DoubleField) -> Decimal | None:
    if msg.isSetField(field_obj):
        msg.getField(field_obj)
        return Decimal(str(field_obj.getValue()))
    return None


def build_new_order_single(req: NewOrderRequest) -> fix44.NewOrderSingle:
    """Build a FIX 4.4 NewOrderSingle (MsgType=D) message."""
    msg = fix44.NewOrderSingle()
    msg.setField(fix.ClOrdID(req.cl_ord_id))
    msg.setField(fix.HandlInst("1"))
    msg.setField(fix.Symbol(req.symbol))
    msg.setField(fix.Side(_SIDE_TO_FIX[req.side]))
    msg.setField(fix.TransactTime())
    msg.setField(fix.OrderQty(float(req.quantity)))
    msg.setField(fix.OrdType(_ORD_TYPE_TO_FIX[req.order_type]))
    msg.setField(fix.TimeInForce(_TIF_TO_FIX[req.time_in_force]))
    if req.limit_price is not None:
        msg.setField(fix.Price(float(req.limit_price)))
    return msg


def parse_new_order_single(msg: fix.Message) -> NewOrderRequest:
    """Parse a FIX 4.4 NewOrderSingle (MsgType=D) into NewOrderRequest."""
    cl_ord_id = _get_str(msg, fix.ClOrdID())
    symbol = _get_str(msg, fix.Symbol())
    side_char = _get_str(msg, fix.Side())
    ord_type_char = _get_str(msg, fix.OrdType())
    qty = _get_decimal(msg, fix.OrderQty())
    price = _get_optional_decimal(msg, fix.Price())
    tif_char = _get_optional_str(msg, fix.TimeInForce())

    if side_char not in _FIX_TO_SIDE:
        raise ValueError(f"Unsupported Side: {side_char}")
    if ord_type_char not in _FIX_TO_ORD_TYPE:
        raise ValueError(f"Unsupported OrdType: {ord_type_char}")
    tif = _FIX_TO_TIF.get(tif_char, TimeInForce.DAY) if tif_char else TimeInForce.DAY

    return NewOrderRequest(
        cl_ord_id=cl_ord_id,
        symbol=symbol,
        side=_FIX_TO_SIDE[side_char],
        order_type=_FIX_TO_ORD_TYPE[ord_type_char],
        quantity=qty,
        limit_price=price,
        time_in_force=tif,
    )


def build_order_cancel_request(req: CancelOrderRequest) -> fix44.OrderCancelRequest:
    """Build a FIX 4.4 OrderCancelRequest (MsgType=F) message."""
    msg = fix44.OrderCancelRequest()
    msg.setField(fix.OrigClOrdID(req.orig_cl_ord_id))
    msg.setField(fix.ClOrdID(req.cl_ord_id))
    msg.setField(fix.Symbol(req.symbol))
    msg.setField(fix.Side(_SIDE_TO_FIX[req.side]))
    msg.setField(fix.TransactTime())
    if req.order_id:
        msg.setField(fix.OrderID(req.order_id))
    return msg


def parse_order_cancel_request(msg: fix.Message) -> CancelOrderRequest:
    """Parse a FIX 4.4 OrderCancelRequest (MsgType=F) into CancelOrderRequest."""
    cl_ord_id = _get_str(msg, fix.ClOrdID())
    orig_cl_ord_id = _get_str(msg, fix.OrigClOrdID())
    symbol = _get_str(msg, fix.Symbol())
    side_char = _get_str(msg, fix.Side())
    order_id = _get_optional_str(msg, fix.OrderID())

    if side_char not in _FIX_TO_SIDE:
        raise ValueError(f"Unsupported Side: {side_char}")

    return CancelOrderRequest(
        cl_ord_id=cl_ord_id,
        orig_cl_ord_id=orig_cl_ord_id,
        symbol=symbol,
        side=_FIX_TO_SIDE[side_char],
        order_id=order_id,
    )


def build_execution_report(event: ExecutionEvent) -> fix44.ExecutionReport:
    """Build a FIX 4.4 ExecutionReport (MsgType=8) message."""
    msg = fix44.ExecutionReport()
    msg.setField(fix.OrderID(event.exchange_order_id))
    msg.setField(fix.ClOrdID(event.cl_ord_id))
    if event.orig_cl_ord_id:
        msg.setField(fix.OrigClOrdID(event.orig_cl_ord_id))
    msg.setField(fix.ExecID(event.exec_id))
    msg.setField(fix.ExecType(_EXEC_TYPE_TO_FIX[event.exec_type]))
    msg.setField(fix.OrdStatus(_ORD_STATUS_TO_FIX[event.ord_status]))
    msg.setField(fix.Symbol(event.symbol))
    msg.setField(fix.Side(_SIDE_TO_FIX[event.side]))
    msg.setField(fix.OrdType(_ORD_TYPE_TO_FIX[event.order_type]))
    msg.setField(fix.TimeInForce(_TIF_TO_FIX[event.time_in_force]))
    msg.setField(fix.OrderQty(float(event.order_qty)))
    if event.limit_price is not None:
        msg.setField(fix.Price(float(event.limit_price)))
    msg.setField(fix.LastQty(float(event.last_qty)))
    msg.setField(fix.LastPx(float(event.last_px)))
    msg.setField(fix.LeavesQty(float(event.leaves_qty)))
    msg.setField(fix.CumQty(float(event.cum_qty)))
    msg.setField(fix.AvgPx(float(event.avg_px)))
    msg.setField(fix.TransactTime())
    if event.text:
        msg.setField(fix.Text(event.text))
    return msg


def parse_execution_report(msg: fix.Message) -> ExecutionEvent:
    """Parse a FIX 4.4 ExecutionReport (MsgType=8) into ExecutionEvent."""
    exec_type_char = _get_str(msg, fix.ExecType())
    ord_status_char = _get_str(msg, fix.OrdStatus())
    side_char = _get_str(msg, fix.Side())
    ord_type_char = _get_optional_str(msg, fix.OrdType()) or fix.OrdType_LIMIT
    tif_char = _get_optional_str(msg, fix.TimeInForce()) or fix.TimeInForce_DAY

    ord_status = _FIX_TO_ORD_STATUS[ord_status_char]
    if exec_type_char == fix.ExecType_TRADE:
        exec_type = (
            ExecType.FILL
            if ord_status == OrderStatus.FILLED
            else ExecType.PARTIAL_FILL
        )
    else:
        exec_type = _FIX_TO_EXEC_TYPE[exec_type_char]

    return ExecutionEvent(
        exec_id=_get_str(msg, fix.ExecID()),
        exchange_order_id=_get_str(msg, fix.OrderID()),
        cl_ord_id=_get_str(msg, fix.ClOrdID()),
        orig_cl_ord_id=_get_optional_str(msg, fix.OrigClOrdID()),
        symbol=_get_str(msg, fix.Symbol()),
        side=_FIX_TO_SIDE[side_char],
        order_type=_FIX_TO_ORD_TYPE.get(ord_type_char, OrderType.LIMIT),
        time_in_force=_FIX_TO_TIF.get(tif_char, TimeInForce.DAY),
        order_qty=_get_optional_decimal(msg, fix.OrderQty()) or Decimal("0"),
        limit_price=_get_optional_decimal(msg, fix.Price()),
        exec_type=exec_type,
        ord_status=ord_status,
        last_qty=_get_optional_decimal(msg, fix.LastQty()) or Decimal("0"),
        last_px=_get_optional_decimal(msg, fix.LastPx()) or Decimal("0"),
        cum_qty=_get_decimal(msg, fix.CumQty()),
        leaves_qty=_get_decimal(msg, fix.LeavesQty()),
        avg_px=_get_decimal(msg, fix.AvgPx()),
        text=_get_optional_str(msg, fix.Text()),
    )


def build_order_cancel_reject(event: CancelRejectEvent) -> fix44.OrderCancelReject:
    """Build a FIX 4.4 OrderCancelReject (MsgType=9) message."""
    msg = fix44.OrderCancelReject()
    msg.setField(fix.OrderID(event.exchange_order_id))
    msg.setField(fix.ClOrdID(event.cl_ord_id))
    msg.setField(fix.OrigClOrdID(event.orig_cl_ord_id))
    msg.setField(fix.OrdStatus(_ORD_STATUS_TO_FIX[event.ord_status]))
    msg.setField(fix.CxlRejResponseTo(event.cxl_rej_response_to))
    msg.setField(fix.CxlRejReason(event.cxl_rej_reason))
    msg.setField(fix.TransactTime())
    msg.setField(fix.Text(event.text))
    return msg


def parse_order_cancel_reject(msg: fix.Message) -> CancelRejectEvent:
    """Parse a FIX 4.4 OrderCancelReject (MsgType=9) into CancelRejectEvent."""
    ord_status_char = _get_str(msg, fix.OrdStatus())
    cxl_reason_field = fix.CxlRejReason()
    cxl_reason = 0
    if msg.isSetField(cxl_reason_field):
        msg.getField(cxl_reason_field)
        cxl_reason = int(cxl_reason_field.getValue())

    return CancelRejectEvent(
        cl_ord_id=_get_str(msg, fix.ClOrdID()),
        orig_cl_ord_id=_get_str(msg, fix.OrigClOrdID()),
        exchange_order_id=_get_str(msg, fix.OrderID()),
        ord_status=_FIX_TO_ORD_STATUS.get(ord_status_char, OrderStatus.REJECTED),
        cxl_rej_response_to=_get_optional_str(msg, fix.CxlRejResponseTo()) or "1",
        cxl_rej_reason=cxl_reason,
        text=_get_optional_str(msg, fix.Text()) or "Cancel rejected",
    )
