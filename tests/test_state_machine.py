"""Unit tests for the order lifecycle state machine."""

import pytest

from minifix.domain.enums import OrderStatus
from minifix.domain.state_machine import InvalidOrderTransitionError, validate_transition


def test_valid_order_lifecycle() -> None:
    assert validate_transition(None, OrderStatus.NEW) == OrderStatus.NEW
    assert validate_transition(OrderStatus.NEW, OrderStatus.PENDING_NEW) == OrderStatus.PENDING_NEW
    assert validate_transition(OrderStatus.PENDING_NEW, OrderStatus.NEW) == OrderStatus.NEW
    assert (
        validate_transition(OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED)
        == OrderStatus.PARTIALLY_FILLED
    )
    assert (
        validate_transition(OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED)
        == OrderStatus.FILLED
    )


def test_valid_cancellation_lifecycle() -> None:
    assert (
        validate_transition(OrderStatus.NEW, OrderStatus.PENDING_CANCEL)
        == OrderStatus.PENDING_CANCEL
    )
    assert (
        validate_transition(OrderStatus.PARTIALLY_FILLED, OrderStatus.PENDING_CANCEL)
        == OrderStatus.PENDING_CANCEL
    )
    assert (
        validate_transition(OrderStatus.PENDING_CANCEL, OrderStatus.CANCELED)
        == OrderStatus.CANCELED
    )


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (OrderStatus.FILLED, OrderStatus.CANCELED),
        (OrderStatus.FILLED, OrderStatus.PENDING_CANCEL),
        (OrderStatus.CANCELED, OrderStatus.FILLED),
        (OrderStatus.REJECTED, OrderStatus.NEW),
        (OrderStatus.PENDING_NEW, OrderStatus.CANCELED),
    ],
)
def test_invalid_state_transitions(
    from_status: OrderStatus, to_status: OrderStatus
) -> None:
    with pytest.raises(InvalidOrderTransitionError):
        validate_transition(from_status, to_status)
