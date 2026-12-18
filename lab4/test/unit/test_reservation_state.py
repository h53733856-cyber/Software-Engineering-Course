"""Isolated tests for reservation transitions, with no database."""
import unittest

from campus_trade.models import Reservation, ReservationStatus as Status
from campus_trade.state_machine import ReservationStateMachine, StateTransitionError


class TestReservationState(unittest.TestCase):
    def assert_transition(self, source, target, allowed=True, **flags):
        reservation = Reservation("r", "p", "b", "s", "request", status=source)
        if allowed:
            trigger = ReservationStateMachine.transition(reservation, target, **flags)
            self.assertTrue(trigger)
            self.assertIs(reservation.status, target)
        else:
            with self.assertRaises(StateTransitionError):
                ReservationStateMachine.transition(reservation, target, **flags)
            self.assertIs(reservation.status, source)

    def test_seller_confirms(self):
        self.assert_transition(Status.WAITING_SELLER, Status.CONFIRMED)

    def test_buyer_cancels_before_confirmation(self):
        self.assert_transition(Status.WAITING_SELLER, Status.CANCELLED)

    def test_waiting_cannot_skip_to_completed(self):
        self.assert_transition(Status.WAITING_SELLER, Status.COMPLETED, False)

    def test_confirmed_can_complete(self):
        self.assert_transition(Status.CONFIRMED, Status.COMPLETED)

    def test_confirmed_can_cancel_by_mutual_agreement(self):
        self.assert_transition(Status.CONFIRMED, Status.CANCELLED, mutual_no_trade=True)

    def test_confirmed_cannot_cancel_without_mutual_agreement(self):
        self.assert_transition(Status.CONFIRMED, Status.CANCELLED, False)

    def test_confirmed_dispute_after_timeout_only(self):
        self.assert_transition(Status.CONFIRMED, Status.PENDING_ADMIN, timeout_met=True)

    def test_confirmed_dispute_with_disabled_seller_only(self):
        self.assert_transition(Status.CONFIRMED, Status.PENDING_ADMIN, seller_disabled=True)

    def test_confirmed_dispute_with_both_conditions(self):
        self.assert_transition(
            Status.CONFIRMED, Status.PENDING_ADMIN, timeout_met=True, seller_disabled=True
        )

    def test_dispute_denied_without_either_condition(self):
        self.assert_transition(Status.CONFIRMED, Status.PENDING_ADMIN, False)

    def test_admin_cancels(self):
        self.assert_transition(Status.PENDING_ADMIN, Status.CANCELLED)

    def test_admin_returns_to_confirmed(self):
        self.assert_transition(Status.PENDING_ADMIN, Status.CONFIRMED)

    def test_admin_completes_trade(self):
        self.assert_transition(Status.PENDING_ADMIN, Status.COMPLETED)

    def test_cancelled_is_terminal(self):
        self.assert_transition(Status.CANCELLED, Status.CONFIRMED, False)

    def test_completed_is_terminal(self):
        self.assert_transition(Status.COMPLETED, Status.CANCELLED, False)
