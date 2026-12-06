"""Domain enumerations for orders, executions, and roles."""

from __future__ import annotations

from enum import StrEnum


class OrderRole(StrEnum):
    """Which side owns the order record."""

    CLIENT = "CLIENT"
    EXCHANGE = "EXCHANGE"


class OrderSide(StrEnum):
    """Order side."""

    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    """Order type."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"


class TimeInForce(StrEnum):
    """Time in force."""

    DAY = "DAY"
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class OrderStatus(StrEnum):
    """Order lifecycle states."""

    NEW = "NEW"
    PENDING_NEW = "PENDING_NEW"
    REJECTED = "REJECTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    PENDING_CANCEL = "PENDING_CANCEL"
    CANCELED = "CANCELED"


class ExecType(StrEnum):
    """FIX 4.4 ExecType values."""

    NEW = "NEW"
    PARTIAL_FILL = "PARTIAL_FILL"
    FILL = "FILL"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
