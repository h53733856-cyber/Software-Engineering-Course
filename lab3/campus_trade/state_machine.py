"""Finite state machines enforcing UML State Diagram transitions and guards."""

from dataclasses import dataclass
from campus_trade.models import (
    AccountStatus,
    Product,
    ProductStatus,
    Reservation,
    ReservationStatus,
    User,
)


class StateTransitionError(Exception):
    """Raised when an invalid state transition or guard condition fails."""


@dataclass(frozen=True)
class TransitionRule:
    """Represents a valid directed edge in a state machine."""

    source: str
    target: str
    trigger: str


class ProductStateMachine:
    """Enforces the 7-state Product Lifecycle from the UML State Diagram.

    States:
        DRAFT, PENDING_REVIEW, ON_SHELF, RESERVED, SOLD, OFF_SHELF, VIOLATION_REMOVED
    """

    ALLOWED_TRANSITIONS: dict[tuple[ProductStatus, ProductStatus], str] = {
        (ProductStatus.DRAFT, ProductStatus.PENDING_REVIEW): "Submit",
        (ProductStatus.PENDING_REVIEW, ProductStatus.DRAFT): "Reject / Withdraw",
        (ProductStatus.PENDING_REVIEW, ProductStatus.ON_SHELF): "Approve",
        (ProductStatus.ON_SHELF, ProductStatus.RESERVED): "Reservation created",
        (ProductStatus.RESERVED, ProductStatus.ON_SHELF): "Reservation ended [eligible]",
        (ProductStatus.RESERVED, ProductStatus.SOLD): "Trade completed",
        (ProductStatus.ON_SHELF, ProductStatus.OFF_SHELF): "Seller takes down",
        (ProductStatus.OFF_SHELF, ProductStatus.ON_SHELF): "Relist [eligible]",
        (ProductStatus.ON_SHELF, ProductStatus.VIOLATION_REMOVED): "Admin removes",
        (ProductStatus.VIOLATION_REMOVED, ProductStatus.ON_SHELF): (
            "Appeal approved [prior on shelf, eligible]"
        ),
    }

    @classmethod
    def can_transition(cls, current: ProductStatus, target: ProductStatus) -> bool:
        """Checks whether a static transition edge exists in the state diagram."""
        return (current, target) in cls.ALLOWED_TRANSITIONS

    @classmethod
    def transition(
        cls,
        product: Product,
        target: ProductStatus,
        seller: User | None = None,
        has_active_reservation: bool = False,
        has_pending_review: bool = False,
    ) -> str:
        """Validates guards and applies a state transition to a Product.

        Args:
            product: Target Product entity.
            target: Desired next ProductStatus.
            seller: Owner User entity (required when checking account eligibility).
            has_active_reservation: True if product still has an open reservation.
            has_pending_review: True if an unapproved review/revision blocks relisting.

        Returns:
            The UML trigger label that fired.

        Raises:
            StateTransitionError: If transition edge or guard predicate fails.
        """
        current = product.status
        if not cls.can_transition(current, target):
            raise StateTransitionError(
                f"Illegal product transition: {current.value} -> {target.value}"
            )

        trigger = cls.ALLOWED_TRANSITIONS[(current, target)]

        # Guard 1: Seller account must be ACTIVE for submission, relisting, or recovery
        if target in {
            ProductStatus.PENDING_REVIEW,
            ProductStatus.ON_SHELF,
        } and seller is not None:
            if seller.account_status != AccountStatus.ACTIVE:
                raise StateTransitionError(
                    f"Guard failed for '{trigger}': seller is {seller.account_status.value}."
                )

        # Guard 2: RESERVED -> ON_SHELF requires no active reservation remaining
        if current == ProductStatus.RESERVED and target == ProductStatus.ON_SHELF:
            if has_active_reservation or has_pending_review:
                raise StateTransitionError(
                    "Guard failed: product cannot return ON_SHELF while active."
                )

        # Guard 3: OFF_SHELF -> ON_SHELF requires no pending review block
        if current == ProductStatus.OFF_SHELF and target == ProductStatus.ON_SHELF:
            if has_pending_review:
                raise StateTransitionError(
                    "Guard failed: pending review prevents relisting OFF_SHELF product."
                )

        # Guard 4: VIOLATION_REMOVED -> ON_SHELF requires prior_status_before_removal == ON_SHELF
        if current == ProductStatus.VIOLATION_REMOVED and target == ProductStatus.ON_SHELF:
            if product.prior_status_before_removal != ProductStatus.ON_SHELF:
                raise StateTransitionError(
                    "Guard failed: appeal recovery requires prior ON_SHELF status."
                )

        # Record prior status before moving into VIOLATION_REMOVED
        if target == ProductStatus.VIOLATION_REMOVED:
            product.prior_status_before_removal = current
        elif target == ProductStatus.ON_SHELF:
            product.prior_status_before_removal = None

        # Update lock flag according to Activity Diagram
        product.locked_for_review = target == ProductStatus.PENDING_REVIEW
        product.status = target
        return trigger


class ReservationStateMachine:
    """Enforces the 5-state Reservation Lifecycle from the UML State Diagram.

    States:
        WAITING_SELLER, CONFIRMED, CANCELLED, PENDING_ADMIN, COMPLETED
    """

    ALLOWED_TRANSITIONS: dict[tuple[ReservationStatus, ReservationStatus], str] = {
        (ReservationStatus.WAITING_SELLER, ReservationStatus.CONFIRMED): "Seller confirms",
        (ReservationStatus.WAITING_SELLER, ReservationStatus.CANCELLED): (
            "Buyer cancels / seller account disabled"
        ),
        (ReservationStatus.CONFIRMED, ReservationStatus.COMPLETED): "Buyer confirms trade",
        (ReservationStatus.CONFIRMED, ReservationStatus.CANCELLED): "Both confirm no trade",
        (ReservationStatus.CONFIRMED, ReservationStatus.PENDING_ADMIN): (
            "Dispute [timeout met] / seller disabled"
        ),
        (ReservationStatus.PENDING_ADMIN, ReservationStatus.CANCELLED): "Admin voids",
        (ReservationStatus.PENDING_ADMIN, ReservationStatus.CONFIRMED): "Admin keeps active",
        (ReservationStatus.PENDING_ADMIN, ReservationStatus.COMPLETED): "Admin confirms trade",
    }

    TERMINAL_STATES: set[ReservationStatus] = {
        ReservationStatus.CANCELLED,
        ReservationStatus.COMPLETED,
    }

    @classmethod
    def can_transition(
        cls,
        current: ReservationStatus,
        target: ReservationStatus,
    ) -> bool:
        """Checks whether a transition edge exists in Reservation Lifecycle."""
        return (current, target) in cls.ALLOWED_TRANSITIONS

    @classmethod
    def transition(
        cls,
        reservation: Reservation,
        target: ReservationStatus,
        timeout_met: bool = False,
        seller_disabled: bool = False,
        mutual_no_trade: bool = False,
    ) -> str:
        """Validates guards and applies a state transition to a Reservation."""
        current = reservation.status
        if current in cls.TERMINAL_STATES:
            raise StateTransitionError(
                f"Reservation is already in terminal state {current.value}."
            )

        if not cls.can_transition(current, target):
            raise StateTransitionError(
                f"Illegal reservation transition: {current.value} -> {target.value}"
            )

        trigger = cls.ALLOWED_TRANSITIONS[(current, target)]

        # Guard: CONFIRMED -> CANCELLED requires mutual confirmation of no trade
        if (
            current == ReservationStatus.CONFIRMED
            and target == ReservationStatus.CANCELLED
            and not mutual_no_trade
        ):
            raise StateTransitionError(
                "Guard failed: both buyer and seller must confirm no trade before cancelling."
            )

        # Guard: CONFIRMED -> PENDING_ADMIN requires dispute timeout or disabled seller
        if (
            current == ReservationStatus.CONFIRMED
            and target == ReservationStatus.PENDING_ADMIN
            and not (timeout_met or seller_disabled)
        ):
            raise StateTransitionError(
                "Guard failed: dispute requires timeout threshold met or seller account disabled."
            )

        reservation.status = target
        return trigger
