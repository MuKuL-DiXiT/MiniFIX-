"""Order lifecycle state machine."""

from __future__ import annotations

from minifix.domain.enums import OrderStatus


class InvalidOrderTransitionError(ValueError):
    """Raised when an order attempts an invalid state transition."""

    def __init__(self, from_status: OrderStatus | None, to_status: OrderStatus) -> None:
        self.from_status = from_status
        self.to_status = to_status
        super().__init__(f"Invalid order state transition: {from_status} -> {to_status}")


ALLOWED_TRANSITIONS: dict[OrderStatus | None, set[OrderStatus]] = {
    None: {OrderStatus.NEW, OrderStatus.PENDING_NEW, OrderStatus.REJECTED},
    OrderStatus.NEW: {
        OrderStatus.PENDING_NEW,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.PENDING_CANCEL,
        OrderStatus.CANCELED,
        OrderStatus.REJECTED,
    },
    OrderStatus.PENDING_NEW: {
        OrderStatus.NEW,
        OrderStatus.REJECTED,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
    },
    OrderStatus.PARTIALLY_FILLED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.PENDING_CANCEL,
        OrderStatus.CANCELED,
    },
    OrderStatus.PENDING_CANCEL: {
        OrderStatus.CANCELED,
        OrderStatus.NEW,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
    },
    OrderStatus.FILLED: set(),
    OrderStatus.CANCELED: set(),
    OrderStatus.REJECTED: set(),
}

TERMINAL_STATUSES: set[OrderStatus] = {
    OrderStatus.FILLED,
    OrderStatus.CANCELED,
    OrderStatus.REJECTED,
}

CANCELABLE_STATUSES: set[OrderStatus] = {
    OrderStatus.NEW,
    OrderStatus.PARTIALLY_FILLED,
}


def validate_transition(
    from_status: OrderStatus | str | None,
    to_status: OrderStatus | str,
) -> OrderStatus:
    """Validate and return the target OrderStatus, or raise InvalidOrderTransitionError."""
    from_enum = OrderStatus(from_status) if from_status is not None else None
    to_enum = OrderStatus(to_status)
    if to_enum not in ALLOWED_TRANSITIONS.get(from_enum, set()):
        raise InvalidOrderTransitionError(from_enum, to_enum)
    return to_enum
