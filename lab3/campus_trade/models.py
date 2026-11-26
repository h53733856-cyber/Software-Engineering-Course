"""Domain models and enumerations aligned with UML Class and State Diagrams."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
import hashlib
import secrets


# ==================== 1. 枚举定义 (对应状态图与类图属性) ====================

class UserRole(str, Enum):
    """System roles defined in UML Use Case and Class Diagrams."""

    CAMPUS_USER = "CAMPUS_USER"
    ADMINISTRATOR = "ADMINISTRATOR"


class AccountStatus(str, Enum):
    """Account states checked in Activity and Sequence Diagrams."""

    UNVERIFIED = "UNVERIFIED"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class ProductStatus(str, Enum):
    """Product lifecycle states from UML State Diagram (7 states)."""

    DRAFT = "DRAFT"
    PENDING_REVIEW = "PENDING_REVIEW"
    ON_SHELF = "ON_SHELF"
    RESERVED = "RESERVED"
    SOLD = "SOLD"
    OFF_SHELF = "OFF_SHELF"
    VIOLATION_REMOVED = "VIOLATION_REMOVED"


class RevisionStatus(str, Enum):
    """Status of a proposed edit revision on an existing product."""

    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReviewResult(str, Enum):
    """Administrator review decision in Activity Diagram."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class AppealStatus(str, Enum):
    """Status of seller's violation or rejection appeal."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReservationStatus(str, Enum):
    """Reservation lifecycle states from UML State Diagram (5 states)."""

    WAITING_SELLER = "WAITING_SELLER"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"
    PENDING_ADMIN = "PENDING_ADMIN"
    COMPLETED = "COMPLETED"


class MessageType(str, Enum):
    """Supported chat message formats in UML Use Case and Class Diagrams."""

    TEXT = "TEXT"
    IMAGE = "IMAGE"
    SYSTEM = "SYSTEM"


# ==================== 2. Account 包 ====================

@dataclass
class User:
    """Represents a campus user (buyer/seller) or platform administrator."""

    user_id: str
    student_id: str
    email: str
    password_hash: str
    role: UserRole = UserRole.CAMPUS_USER
    account_status: AccountStatus = AccountStatus.UNVERIFIED
    display_name: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @staticmethod
    def hash_password(raw_password: str, salt: str | None = None) -> str:
        """Hashes a plaintext password with a random or provided salt."""
        actual_salt = salt or secrets.token_hex(8)
        digest = hashlib.sha256(f"{actual_salt}:{raw_password}".encode("utf-8")).hexdigest()
        return f"{actual_salt}${digest}"

    def verify_password(self, raw_password: str) -> bool:
        """Verifies a plaintext password against stored password_hash."""
        if "$" not in self.password_hash:
            return False
        salt, _ = self.password_hash.split("$", 1)
        return self.hash_password(raw_password, salt) == self.password_hash

    def login(self, raw_password: str) -> bool:
        """Validates credentials and checks that account is not disabled."""
        if self.account_status == AccountStatus.DISABLED:
            return False
        return self.verify_password(raw_password)

    def is_eligible_to_trade(self) -> bool:
        """Checks whether the user account is active and verified."""
        return self.account_status == AccountStatus.ACTIVE


# ==================== 3. Product Management 包 ====================

@dataclass
class Product:
    """Core second-hand listing entity."""

    product_id: str
    seller_id: str
    title: str
    description: str
    category: str
    price: Decimal
    status: ProductStatus = ProductStatus.DRAFT
    prior_status_before_removal: ProductStatus | None = None
    locked_for_review: bool = False
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def save_draft(self, title: str, description: str, category: str, price: Decimal) -> None:
        """Updates listing fields while in DRAFT state."""
        if self.status != ProductStatus.DRAFT or self.locked_for_review:
            raise ValueError("Only unlocked DRAFT products can be edited directly.")
        self.title = title.strip()
        self.description = description.strip()
        self.category = category.strip()
        self.price = Decimal(str(price))
        self.updated_at = datetime.now().isoformat(timespec="seconds")

    def submit_for_review(self) -> None:
        """Transitions product from DRAFT to PENDING_REVIEW and locks content."""
        if self.status != ProductStatus.DRAFT:
            raise ValueError(f"Cannot submit product from status {self.status.value}.")
        if not self.title or not self.category or self.price <= Decimal("0"):
            raise ValueError("Title, category, and positive price are required.")
        self.status = ProductStatus.PENDING_REVIEW
        self.locked_for_review = True
        self.updated_at = datetime.now().isoformat(timespec="seconds")


@dataclass
class ProductRevision:
    """Proposed edits to an already approved/on-shelf product."""

    revision_id: str
    product_id: str
    proposed_title: str
    proposed_description: str
    proposed_category: str
    proposed_price: Decimal
    status: RevisionStatus = RevisionStatus.PENDING_REVIEW
    reviewer_note: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def submit_for_review(self) -> None:
        """Marks revision as pending administrator review."""
        if self.proposed_price <= Decimal("0") or not self.proposed_title.strip():
            raise ValueError("Revision must include a valid title and positive price.")
        self.status = RevisionStatus.PENDING_REVIEW


@dataclass
class ProductReview:
    """Audit record created when an administrator reviews a listing."""

    review_id: str
    product_id: str
    admin_id: str
    result: ReviewResult | None = None
    rejection_reason: str = ""
    reviewed_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def approve(self) -> None:
        """Records an approval outcome."""
        self.result = ReviewResult.APPROVED
        self.rejection_reason = ""
        self.reviewed_at = datetime.now().isoformat(timespec="seconds")

    def reject(self, reason: str) -> None:
        """Records a rejection outcome with mandatory feedback."""
        if not reason or not reason.strip():
            raise ValueError("Rejection reason must not be empty.")
        self.result = ReviewResult.REJECTED
        self.rejection_reason = reason.strip()
        self.reviewed_at = datetime.now().isoformat(timespec="seconds")


@dataclass
class Appeal:
    """Seller appeal against violation removal or listing rejection."""

    appeal_id: str
    product_id: str
    seller_id: str
    reason: str
    status: AppealStatus = AppealStatus.PENDING
    admin_note: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def submit(self) -> None:
        """Validates and submits the appeal."""
        if not self.reason or not self.reason.strip():
            raise ValueError("Appeal reason cannot be empty.")
        self.status = AppealStatus.PENDING


# ==================== 4. Reservation and Transaction 包 ====================

@dataclass
class Reservation:
    """Represents a buyer's reservation request on an ON_SHELF product."""

    reservation_id: str
    product_id: str
    buyer_id: str
    seller_id: str
    request_key: str
    status: ReservationStatus = ReservationStatus.WAITING_SELLER
    dispute_reason: str = ""
    buyer_confirmed_no_trade: bool = False
    seller_confirmed_no_trade: bool = False
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def create(self) -> None:
        """Initializes reservation in WAITING_SELLER state."""
        if not self.request_key.strip():
            raise ValueError("Idempotency request_key is required.")
        self.status = ReservationStatus.WAITING_SELLER
        self.updated_at = datetime.now().isoformat(timespec="seconds")

    def confirm_by_seller(self) -> None:
        """Transitions reservation from WAITING_SELLER to CONFIRMED."""
        if self.status != ReservationStatus.WAITING_SELLER:
            raise ValueError(f"Seller cannot confirm reservation in state {self.status.value}.")
        self.status = ReservationStatus.CONFIRMED
        self.updated_at = datetime.now().isoformat(timespec="seconds")

    def cancel_by_buyer(self) -> None:
        """Transitions reservation from WAITING_SELLER to CANCELLED."""
        if self.status != ReservationStatus.WAITING_SELLER:
            raise ValueError(
                f"Buyer can only cancel while WAITING_SELLER, got {self.status.value}."
            )
        self.status = ReservationStatus.CANCELLED
        self.updated_at = datetime.now().isoformat(timespec="seconds")


@dataclass
class TransactionRecord:
    """Immutable record generated when a confirmed reservation completes."""

    transaction_id: str
    reservation_id: str
    product_id: str
    buyer_id: str
    seller_id: str
    final_price: Decimal
    completed_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


# ==================== 5. Messaging 包 ====================

@dataclass
class ChatMessage:
    """Single message inside a ChatSession (supports text and image URLs)."""

    message_id: str
    session_id: str
    sender_id: str
    message_type: MessageType = MessageType.TEXT
    content: str = ""
    image_url: str = ""
    sent_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def send(self) -> None:
        """Validates message payload before persistence."""
        if self.message_type == MessageType.TEXT and not self.content.strip():
            raise ValueError("Text message content cannot be empty.")
        if self.message_type == MessageType.IMAGE and not self.image_url.strip():
            raise ValueError("Image message requires a valid image_url.")
        self.sent_at = datetime.now().isoformat(timespec="seconds")


@dataclass
class ChatSession:
    """Conversation thread bound to a product between a buyer and a seller."""

    session_id: str
    product_id: str
    buyer_id: str
    seller_id: str
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    messages: list[ChatMessage] = field(default_factory=list)
