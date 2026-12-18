"""Application services implementing UML Component Diagram (M1-M8), Activity, and Sequence flows."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import uuid
from campus_trade.database import DatabaseManager
from campus_trade.models import (
    AccountStatus,
    Appeal,
    AppealStatus,
    ChatMessage,
    ChatSession,
    MessageType,
    Product,
    ProductReview,
    ProductRevision,
    ProductStatus,
    Reservation,
    ReservationStatus,
    RevisionStatus,
    TransactionRecord,
    User,
    UserRole,
)
from campus_trade.state_machine import (
    ProductStateMachine,
    ReservationStateMachine,
    StateTransitionError,
)


class BusinessRuleError(Exception):
    """Raised when a domain invariant, permission check, or workflow constraint is violated."""


def _new_id(prefix: str) -> str:
    """Generates a readable, collision-resistant entity ID."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


# ==================== Component 1: User & Personal Service (M1, M5) ====================

class UserService:
    """Implements M1 (User & Permission Manage) and M5 (Personal Center)."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def register_user(
        self,
        student_id: str,
        email: str,
        raw_password: str,
        display_name: str,
        role: UserRole = UserRole.CAMPUS_USER,
        auto_verify: bool = False,
    ) -> User:
        """Registers a campus user and optionally verifies campus email immediately."""
        clean_email = email.strip().lower()
        if not clean_email.endswith(".edu.cn") and not clean_email.endswith(".edu"):
            raise BusinessRuleError("Registration requires a valid campus email (.edu / .edu.cn).")
        if len(raw_password) < 6:
            raise BusinessRuleError("Password must be at least 6 characters long.")
        if self.db.get_user_by_email(clean_email):
            raise BusinessRuleError(f"Email '{clean_email}' is already registered.")

        user = User(
            user_id=_new_id("usr"),
            student_id=student_id.strip(),
            email=clean_email,
            password_hash=User.hash_password(raw_password),
            role=role,
            account_status=AccountStatus.ACTIVE if auto_verify else AccountStatus.UNVERIFIED,
            display_name=display_name.strip() or student_id.strip(),
        )
        self.db.save_user(user)
        self.db.append_log(user.user_id, "REGISTER_USER", "USER", user.user_id, clean_email)
        return user

    def verify_campus_email(self, user_id: str) -> User:
        """Activates an UNVERIFIED account after campus email verification (Use Case U1)."""
        user = self.require_user(user_id)
        if user.account_status == AccountStatus.DISABLED:
            raise BusinessRuleError("Disabled account cannot be verified.")
        user.account_status = AccountStatus.ACTIVE
        self.db.save_user(user)
        self.db.append_log(user.user_id, "VERIFY_EMAIL", "USER", user.user_id, user.email)
        return user

    def authenticate(self, email: str, raw_password: str) -> User:
        """Authenticates user credentials (Use Case U1 & Class User.login)."""
        user = self.db.get_user_by_email(email.strip().lower())
        if not user or not user.login(raw_password):
            raise BusinessRuleError("Invalid email/password or account is disabled.")
        self.db.append_log(user.user_id, "LOGIN", "USER", user.user_id, "Login succeeded")
        return user

    def require_user(self, user_id: str) -> User:
        """Fetches a user or raises BusinessRuleError if not found."""
        user = self.db.get_user_by_id(user_id)
        if not user:
            raise BusinessRuleError(f"User '{user_id}' does not exist.")
        return user

    def require_active_user(self, user_id: str) -> User:
        """Verifies user exists and is ACTIVE (Component dependency check)."""
        user = self.require_user(user_id)
        if not user.is_eligible_to_trade():
            raise BusinessRuleError(
                f"User '{user.display_name}' is not eligible (status={user.account_status.value})."
            )
        return user

    def require_admin(self, admin_id: str) -> User:
        """Verifies user exists, is ACTIVE, and holds ADMINISTRATOR role."""
        user = self.require_active_user(admin_id)
        if user.role != UserRole.ADMINISTRATOR:
            raise BusinessRuleError("Administrator privileges required.")
        return user

    def set_account_status(
        self,
        admin_id: str,
        target_user_id: str,
        new_status: AccountStatus,
    ) -> User:
        """Allows admin to enable/disable user accounts (Use Case A3).

        When disabling a seller, cascades state changes to active reservations
        as specified in the UML State Diagram:
        - WAITING_SELLER -> CANCELLED
        - CONFIRMED -> PENDING_ADMIN
        """
        self.require_admin(admin_id)
        target = self.require_user(target_user_id)
        target.account_status = new_status
        self.db.save_user(target)

        if new_status == AccountStatus.DISABLED:
            for res in self.db.list_reservations_for_user(target.user_id):
                if res.seller_id != target.user_id:
                    continue
                if res.status == ReservationStatus.WAITING_SELLER:
                    ReservationStateMachine.transition(
                        res, ReservationStatus.CANCELLED, seller_disabled=True
                    )
                    res.updated_at = datetime.now().isoformat(timespec="seconds")
                    self.db.save_reservation(res)
                    product = self.db.get_product(res.product_id)
                    if product and product.status == ProductStatus.RESERVED:
                        ProductStateMachine.transition(product, ProductStatus.ON_SHELF)
                        self.db.save_product(product)
                elif res.status == ReservationStatus.CONFIRMED:
                    ReservationStateMachine.transition(
                        res, ReservationStatus.PENDING_ADMIN, seller_disabled=True
                    )
                    res.dispute_reason = "Seller account disabled while reservation confirmed"
                    res.updated_at = datetime.now().isoformat(timespec="seconds")
                    self.db.save_reservation(res)

        self.db.append_log(
            admin_id,
            "SET_ACCOUNT_STATUS",
            "USER",
            target_user_id,
            f"status={new_status.value}",
        )
        return target

    def get_personal_center_summary(self, user_id: str) -> dict[str, object]:
        """Aggregates listings, reservations, and transaction records (Module M5 / U7)."""
        user = self.require_user(user_id)
        products = self.db.list_products(seller_id=user.user_id)
        reservations = self.db.list_reservations_for_user(user.user_id)
        transactions = self.db.list_transactions(user_id=user.user_id)
        return {
            "user": user,
            "my_products": products,
            "my_reservations": reservations,
            "my_transactions": transactions,
        }


# ==================== Component 2: Product Service (M2, M3, M4) ====================

class ProductService:
    """Implements M2 (Publish & Manage), M3 (Review & Appeals), and M4 (Browse & Query)."""

    def __init__(self, db: DatabaseManager, user_service: UserService) -> None:
        self.db = db
        self.user_service = user_service

    # --- M2: Product Publish & Manage ---

    @staticmethod
    def _validate_draft_details(
        title: str,
        description: str,
        category: str,
        price: Decimal | str | float,
    ) -> Decimal:
        if not (title.strip() and description.strip() and category.strip()):
            raise BusinessRuleError("Product title, description, and category cannot be empty.")
        try:
            decimal_price = Decimal(str(price))
        except InvalidOperation as exc:
            raise BusinessRuleError("Product price must be a finite number.") from exc
        if not decimal_price.is_finite():
            raise BusinessRuleError("Product price must be a finite number.")
        if decimal_price <= 0:
            raise BusinessRuleError("Product price must be greater than zero.")
        return decimal_price

    def create_draft(
        self,
        seller_id: str,
        title: str,
        description: str,
        category: str,
        price: Decimal | str | float,
    ) -> Product:
        """Creates a new product listing in DRAFT state (Activity Diagram Step 1)."""
        seller = self.user_service.require_active_user(seller_id)
        decimal_price = self._validate_draft_details(title, description, category, price)

        product = Product(
            product_id=_new_id("prd"),
            seller_id=seller.user_id,
            title=title.strip(),
            description=description.strip(),
            category=category.strip(),
            price=decimal_price,
            status=ProductStatus.DRAFT,
        )
        self.db.save_product(product)
        self.db.append_log(seller.user_id, "CREATE_DRAFT", "PRODUCT", product.product_id, title)
        return product

    def update_draft(
        self,
        seller_id: str,
        product_id: str,
        title: str,
        description: str,
        category: str,
        price: Decimal | str | float,
    ) -> Product:
        """Edits an unlocked DRAFT listing (Activity Diagram revision loop)."""
        self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller_id:
            raise BusinessRuleError("Only the product owner can edit this draft.")
        decimal_price = self._validate_draft_details(title, description, category, price)
        try:
            product.save_draft(title, description, category, decimal_price)
        except ValueError as exc:
            raise BusinessRuleError(str(exc)) from exc
        self.db.save_product(product)
        self.db.append_log(seller_id, "UPDATE_DRAFT", "PRODUCT", product.product_id, title)
        return product

    def submit_for_review(self, seller_id: str, product_id: str) -> Product:
        """Submits a DRAFT product for admin review and locks content (Activity Diagram)."""
        seller = self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller.user_id:
            raise BusinessRuleError("Only the product owner can submit for review.")
        if product.status == ProductStatus.DRAFT:
            self._validate_draft_details(
                product.title, product.description, product.category, product.price
            )
        try:
            ProductStateMachine.transition(product, ProductStatus.PENDING_REVIEW, seller=seller)
            product.updated_at = datetime.now().isoformat(timespec="seconds")
        except StateTransitionError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_product(product)
        self.db.append_log(seller.user_id, "SUBMIT_REVIEW", "PRODUCT", product.product_id)
        return product

    def withdraw_review(self, seller_id: str, product_id: str) -> Product:
        """Withdraws a PENDING_REVIEW listing back to DRAFT (State Diagram: Reject / Withdraw)."""
        seller = self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller.user_id:
            raise BusinessRuleError("Only the product owner can withdraw review.")
        try:
            ProductStateMachine.transition(product, ProductStatus.DRAFT, seller=seller)
            product.updated_at = datetime.now().isoformat(timespec="seconds")
        except StateTransitionError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_product(product)
        self.db.append_log(seller.user_id, "WITHDRAW_REVIEW", "PRODUCT", product.product_id)
        return product

    def take_down_product(self, seller_id: str, product_id: str) -> Product:
        """Takes an ON_SHELF product off shelf (State Diagram: Seller takes down)."""
        seller = self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller.user_id:
            raise BusinessRuleError("Only the product owner can take down this listing.")
        try:
            ProductStateMachine.transition(product, ProductStatus.OFF_SHELF, seller=seller)
            product.updated_at = datetime.now().isoformat(timespec="seconds")
        except StateTransitionError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_product(product)
        self.db.append_log(seller.user_id, "TAKE_DOWN", "PRODUCT", product.product_id)
        return product

    def relist_product(self, seller_id: str, product_id: str) -> Product:
        """Relists an OFF_SHELF product back to ON_SHELF if eligible."""
        seller = self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller.user_id:
            raise BusinessRuleError("Only the product owner can relist this listing.")
        try:
            ProductStateMachine.transition(product, ProductStatus.ON_SHELF, seller=seller)
            product.updated_at = datetime.now().isoformat(timespec="seconds")
        except StateTransitionError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_product(product)
        self.db.append_log(seller.user_id, "RELIST", "PRODUCT", product.product_id)
        return product

    def propose_revision(
        self,
        seller_id: str,
        product_id: str,
        new_title: str,
        new_description: str,
        new_category: str,
        new_price: Decimal | str | float,
    ) -> ProductRevision:
        """Creates a separate ProductRevision for an ON_SHELF listing (State Diagram note)."""
        self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller_id:
            raise BusinessRuleError("Only the product owner can propose revisions.")
        if product.status != ProductStatus.ON_SHELF:
            raise BusinessRuleError("Revisions apply only to ON_SHELF products.")

        revision = ProductRevision(
            revision_id=_new_id("rev"),
            product_id=product.product_id,
            proposed_title=new_title.strip(),
            proposed_description=new_description.strip(),
            proposed_category=new_category.strip(),
            proposed_price=Decimal(str(new_price)),
        )
        try:
            revision.submit_for_review()
        except ValueError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_revision(revision)
        self.db.append_log(seller_id, "PROPOSE_REVISION", "REVISION", revision.revision_id)
        return revision

    # --- M3: Product Review & Appeals ---

    def review_product(
        self,
        admin_id: str,
        product_id: str,
        approved: bool,
        rejection_reason: str = "",
    ) -> ProductReview:
        """Administrator approves or rejects a PENDING_REVIEW listing (Activity Diagram)."""
        self.user_service.require_admin(admin_id)
        product = self.require_product(product_id)
        seller = self.user_service.require_user(product.seller_id)

        review = ProductReview(
            review_id=_new_id("rvw"),
            product_id=product.product_id,
            admin_id=admin_id,
        )
        try:
            if approved:
                review.approve()
                ProductStateMachine.transition(product, ProductStatus.ON_SHELF, seller=seller)
            else:
                review.reject(rejection_reason)
                ProductStateMachine.transition(product, ProductStatus.DRAFT, seller=seller)
        except (ValueError, StateTransitionError) as exc:
            raise BusinessRuleError(str(exc)) from exc

        product.updated_at = datetime.now().isoformat(timespec="seconds")
        self.db.save_product(product)
        self.db.save_review(review)
        self.db.append_log(
            admin_id,
            "REVIEW_PRODUCT",
            "PRODUCT",
            product.product_id,
            f"approved={approved}; reason={review.rejection_reason}",
        )
        return review

    def review_revision(
        self,
        admin_id: str,
        revision_id: str,
        approved: bool,
        note: str = "",
    ) -> ProductRevision:
        """Approves or rejects a ProductRevision without disturbing current shelf status."""
        self.user_service.require_admin(admin_id)
        revision = self.db.get_revision(revision_id)
        if not revision:
            raise BusinessRuleError(f"Revision '{revision_id}' not found.")
        if revision.status != RevisionStatus.PENDING_REVIEW:
            raise BusinessRuleError("Revision has already been processed.")

        product = self.require_product(revision.product_id)
        if approved:
            revision.status = RevisionStatus.APPROVED
            revision.reviewer_note = note.strip()
            product.title = revision.proposed_title
            product.description = revision.proposed_description
            product.category = revision.proposed_category
            product.price = revision.proposed_price
            product.updated_at = datetime.now().isoformat(timespec="seconds")
            self.db.save_product(product)
        else:
            if not note.strip():
                raise BusinessRuleError("Rejection note is required when rejecting a revision.")
            revision.status = RevisionStatus.REJECTED
            revision.reviewer_note = note.strip()

        self.db.save_revision(revision)
        self.db.append_log(
            admin_id,
            "REVIEW_REVISION",
            "REVISION",
            revision.revision_id,
            f"approved={approved}",
        )
        return revision

    def remove_for_violation(self, admin_id: str, product_id: str, reason: str) -> Product:
        """Removes an ON_SHELF product due to policy violation (Use Case A2)."""
        self.user_service.require_admin(admin_id)
        if not reason.strip():
            raise BusinessRuleError("Violation reason must be specified.")
        product = self.require_product(product_id)
        try:
            ProductStateMachine.transition(product, ProductStatus.VIOLATION_REMOVED)
        except StateTransitionError as exc:
            raise BusinessRuleError(str(exc)) from exc

        product.updated_at = datetime.now().isoformat(timespec="seconds")
        self.db.save_product(product)
        self.db.append_log(admin_id, "VIOLATION_REMOVE", "PRODUCT", product.product_id, reason)
        return product

    def submit_appeal(self, seller_id: str, product_id: str, reason: str) -> Appeal:
        """Submits an appeal for a violation-removed listing (Use Case U3)."""
        self.user_service.require_active_user(seller_id)
        product = self.require_product(product_id)
        if product.seller_id != seller_id:
            raise BusinessRuleError("Only the product owner can submit an appeal.")
        if product.status != ProductStatus.VIOLATION_REMOVED:
            raise BusinessRuleError("Appeals apply to VIOLATION_REMOVED products.")

        appeal = Appeal(
            appeal_id=_new_id("apl"),
            product_id=product.product_id,
            seller_id=seller_id,
            reason=reason.strip(),
        )
        try:
            appeal.submit()
        except ValueError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_appeal(appeal)
        self.db.append_log(seller_id, "SUBMIT_APPEAL", "APPEAL", appeal.appeal_id, reason)
        return appeal

    def handle_appeal(
        self,
        admin_id: str,
        appeal_id: str,
        approved: bool,
        admin_note: str = "",
    ) -> Appeal:
        """Resolves a seller appeal; restores ON_SHELF only if prior status & seller allow."""
        self.user_service.require_admin(admin_id)
        appeal = self.db.get_appeal(appeal_id)
        if not appeal:
            raise BusinessRuleError(f"Appeal '{appeal_id}' not found.")
        if appeal.status != AppealStatus.PENDING:
            raise BusinessRuleError("Appeal has already been resolved.")

        product = self.require_product(appeal.product_id)
        seller = self.user_service.require_user(appeal.seller_id)

        if approved:
            try:
                ProductStateMachine.transition(product, ProductStatus.ON_SHELF, seller=seller)
            except StateTransitionError as exc:
                raise BusinessRuleError(str(exc)) from exc
            appeal.status = AppealStatus.APPROVED
            product.updated_at = datetime.now().isoformat(timespec="seconds")
            self.db.save_product(product)
        else:
            appeal.status = AppealStatus.REJECTED

        appeal.admin_note = admin_note.strip()
        self.db.save_appeal(appeal)
        self.db.append_log(
            admin_id,
            "HANDLE_APPEAL",
            "APPEAL",
            appeal.appeal_id,
            f"approved={approved}; note={appeal.admin_note}",
        )
        return appeal

    # --- M4: Product Browse & Query ---

    def require_product(self, product_id: str) -> Product:
        """Fetches a product by ID or raises BusinessRuleError."""
        product = self.db.get_product(product_id)
        if not product:
            raise BusinessRuleError(f"Product '{product_id}' not found.")
        return product

    def browse_on_shelf(
        self,
        category: str | None = None,
        keyword: str | None = None,
    ) -> list[Product]:
        """Searches publicly visible ON_SHELF products (Use Case U2)."""
        return self.db.list_products(
            status=ProductStatus.ON_SHELF,
            category=category,
            keyword=keyword,
        )


# ==================== Component 3: Trade & Chat Service (M6, M7) ====================

@dataclass(frozen=True)
class ReserveResult:
    """Structured outcome returned by Reservation Sequence flow."""

    success: bool
    idempotent_replay: bool
    message: str
    reservation: Reservation | None = None


class TradeService:
    """Implements M6 (Reservation & Transaction Management) and M7 (Product Chat)."""

    def __init__(
        self,
        db: DatabaseManager,
        user_service: UserService,
        product_service: ProductService,
    ) -> None:
        self.db = db
        self.user_service = user_service
        self.product_service = product_service

    # --- M6: Atomic Reservation Sequence (UML Sequence Diagram) ---

    def _precheck_reservation(
        self,
        product_id: str,
        buyer_id: str,
        clean_key: str,
    ) -> ReserveResult | None:
        """Runs preliminary eligibility, availability, and idempotency checks."""
        buyer = self.user_service.require_user(buyer_id)
        if not buyer.is_eligible_to_trade():
            return ReserveResult(False, False, "Reject request: buyer account is blocked.")

        prelim_product = self.product_service.require_product(product_id)
        if prelim_product.seller_id == buyer.user_id:
            return ReserveResult(False, False, "Reject request: seller cannot reserve own product.")

        seller = self.user_service.require_user(prelim_product.seller_id)
        if not seller.is_eligible_to_trade():
            return ReserveResult(False, False, "Reject request: seller account is blocked.")

        existing_fast = self.db.get_reservation_by_request_key(clean_key)
        if existing_fast:
            return ReserveResult(
                True,
                True,
                f"Duplicate request: returning existing status ({existing_fast.status.value}).",
                existing_fast,
            )
        if prelim_product.status != ProductStatus.ON_SHELF:
            return ReserveResult(
                False,
                False,
                f"Reject request: product unavailable ({prelim_product.status.value}).",
            )
        return None

    def reserve_product(
        self,
        product_id: str,
        buyer_id: str,
        request_key: str,
    ) -> ReserveResult:
        """Executes the atomic reservation transaction from the UML Sequence Diagram."""
        if not request_key or not request_key.strip():
            raise BusinessRuleError("Idempotency request_key must not be empty.")
        clean_key = request_key.strip()

        precheck_fail = self._precheck_reservation(product_id, buyer_id, clean_key)
        if precheck_fail is not None:
            return precheck_fail

        with self.db.atomic_transaction():
            existing_locked = self.db.get_reservation_by_request_key(clean_key)
            if existing_locked:
                return ReserveResult(
                    True,
                    True,
                    f"Duplicate request: returning existing status ({existing_locked.status.value}).",
                    existing_locked,
                )

            locked_product = self.product_service.require_product(product_id)
            locked_buyer = self.user_service.require_user(buyer_id)
            locked_seller = self.user_service.require_user(locked_product.seller_id)
            if not (locked_buyer.is_eligible_to_trade() and locked_seller.is_eligible_to_trade()):
                return ReserveResult(False, False, "Reject request: account status changed.")

            active_res = self.db.get_active_reservation_for_product(product_id)
            if locked_product.status != ProductStatus.ON_SHELF or active_res is not None:
                return ReserveResult(
                    False,
                    False,
                    "Reject request: product already reserved or unavailable.",
                )

            reservation = Reservation(
                reservation_id=_new_id("res"),
                product_id=locked_product.product_id,
                buyer_id=locked_buyer.user_id,
                seller_id=locked_seller.user_id,
                request_key=clean_key,
            )
            reservation.create()
            ProductStateMachine.transition(locked_product, ProductStatus.RESERVED)
            locked_product.updated_at = datetime.now().isoformat(timespec="seconds")

            self.db.save_reservation(reservation)
            self.db.save_product(locked_product)
            self.db.append_log(
                locked_buyer.user_id,
                "CREATE_RESERVATION",
                "RESERVATION",
                reservation.reservation_id,
                f"product={locked_product.product_id}; key={clean_key}",
            )
            return ReserveResult(
                True,
                False,
                "Reservation successful (WAITING_SELLER).",
                reservation,
            )

    def seller_respond_reservation(
        self,
        seller_id: str,
        reservation_id: str,
        accept: bool,
    ) -> Reservation:
        """Seller confirms or rejects a WAITING_SELLER reservation (State Diagram)."""
        self.user_service.require_active_user(seller_id)
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            if res.seller_id != seller_id:
                raise BusinessRuleError("Only the listing seller can respond to this reservation.")
            product = self.product_service.require_product(res.product_id)

            if accept:
                try:
                    res.confirm_by_seller()
                except ValueError as exc:
                    raise BusinessRuleError(str(exc)) from exc
                self.db.save_reservation(res)
                self.db.append_log(
                    seller_id,
                    "CONFIRM_RESERVATION",
                    "RESERVATION",
                    res.reservation_id,
                )
                return res

            if res.status != ReservationStatus.WAITING_SELLER:
                raise BusinessRuleError("Can only reject a reservation in WAITING_SELLER state.")
            res.status = ReservationStatus.CANCELLED
            res.updated_at = datetime.now().isoformat(timespec="seconds")
            ProductStateMachine.transition(product, ProductStatus.ON_SHELF)
            product.updated_at = datetime.now().isoformat(timespec="seconds")
            self.db.save_reservation(res)
            self.db.save_product(product)
            self.db.append_log(
                seller_id,
                "REJECT_RESERVATION",
                "RESERVATION",
                res.reservation_id,
            )
            return res

    def buyer_cancel_reservation(self, buyer_id: str, reservation_id: str) -> Reservation:
        """Buyer cancels a WAITING_SELLER reservation and releases product back to ON_SHELF."""
        self.user_service.require_active_user(buyer_id)
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            if res.buyer_id != buyer_id:
                raise BusinessRuleError("Only the buyer can cancel this reservation.")
            try:
                res.cancel_by_buyer()
            except ValueError as exc:
                raise BusinessRuleError(str(exc)) from exc

            product = self.product_service.require_product(res.product_id)
            ProductStateMachine.transition(product, ProductStatus.ON_SHELF)
            product.updated_at = datetime.now().isoformat(timespec="seconds")

            self.db.save_reservation(res)
            self.db.save_product(product)
            self.db.append_log(
                buyer_id,
                "CANCEL_RESERVATION",
                "RESERVATION",
                res.reservation_id,
            )
            return res

    def confirm_trade_completed(
        self,
        buyer_id: str,
        reservation_id: str,
        final_price: Decimal | str | float | None = None,
    ) -> TransactionRecord:
        """Buyer confirms offline trade outcome; marks product SOLD and creates TransactionRecord."""
        self.user_service.require_active_user(buyer_id)
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            if res.buyer_id != buyer_id:
                raise BusinessRuleError("Only the buyer can confirm trade completion.")

            try:
                ReservationStateMachine.transition(res, ReservationStatus.COMPLETED)
            except StateTransitionError as exc:
                raise BusinessRuleError(str(exc)) from exc

            product = self.product_service.require_product(res.product_id)
            ProductStateMachine.transition(product, ProductStatus.SOLD)

            now = datetime.now().isoformat(timespec="seconds")
            res.updated_at = now
            product.updated_at = now

            agreed_price = Decimal(str(final_price)) if final_price is not None else product.price
            if agreed_price <= Decimal("0"):
                raise BusinessRuleError("Final transaction price must be positive.")

            tx = TransactionRecord(
                transaction_id=_new_id("txn"),
                reservation_id=res.reservation_id,
                product_id=product.product_id,
                buyer_id=res.buyer_id,
                seller_id=res.seller_id,
                final_price=agreed_price,
                completed_at=now,
            )
            self.db.save_reservation(res)
            self.db.save_product(product)
            self.db.save_transaction(tx)
            self.db.append_log(
                buyer_id,
                "COMPLETE_TRADE",
                "TRANSACTION",
                tx.transaction_id,
                f"price={agreed_price}",
            )
            return tx

    def confirm_no_trade(self, actor_id: str, reservation_id: str) -> Reservation:
        """Records mutual agreement that no offline trade occurred (CONFIRMED -> CANCELLED)."""
        self.user_service.require_active_user(actor_id)
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            if actor_id == res.buyer_id:
                res.buyer_confirmed_no_trade = True
            elif actor_id == res.seller_id:
                res.seller_confirmed_no_trade = True
            else:
                raise BusinessRuleError("Only reservation participants can confirm no-trade.")

            if res.buyer_confirmed_no_trade and res.seller_confirmed_no_trade:
                try:
                    ReservationStateMachine.transition(
                        res, ReservationStatus.CANCELLED, mutual_no_trade=True
                    )
                except StateTransitionError as exc:
                    raise BusinessRuleError(str(exc)) from exc

                product = self.product_service.require_product(res.product_id)
                ProductStateMachine.transition(product, ProductStatus.ON_SHELF)
                product.updated_at = datetime.now().isoformat(timespec="seconds")
                self.db.save_product(product)

            res.updated_at = datetime.now().isoformat(timespec="seconds")
            self.db.save_reservation(res)
            self.db.append_log(actor_id, "CONFIRM_NO_TRADE", "RESERVATION", res.reservation_id)
            return res

    def raise_dispute(
        self,
        actor_id: str,
        reservation_id: str,
        reason: str,
        timeout_met: bool = True,
    ) -> Reservation:
        """Escalates a CONFIRMED reservation to PENDING_ADMIN (Use Case A4 & State Diagram)."""
        self.user_service.require_active_user(actor_id)
        if not reason.strip():
            raise BusinessRuleError("Dispute reason is required.")
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            if actor_id not in {res.buyer_id, res.seller_id}:
                raise BusinessRuleError("Only buyer or seller may raise a dispute.")
            try:
                ReservationStateMachine.transition(
                    res, ReservationStatus.PENDING_ADMIN, timeout_met=timeout_met
                )
            except StateTransitionError as exc:
                raise BusinessRuleError(str(exc)) from exc

            res.dispute_reason = reason.strip()
            res.updated_at = datetime.now().isoformat(timespec="seconds")
            self.db.save_reservation(res)
            self.db.append_log(
                actor_id,
                "RAISE_DISPUTE",
                "RESERVATION",
                res.reservation_id,
                reason,
            )
            return res

    def resolve_dispute(
        self,
        admin_id: str,
        reservation_id: str,
        outcome: ReservationStatus,
    ) -> Reservation:
        """Administrator resolves a PENDING_ADMIN reservation (CANCELLED, CONFIRMED, or COMPLETED)."""
        self.user_service.require_admin(admin_id)
        with self.db.atomic_transaction():
            res = self._require_reservation(reservation_id)
            try:
                ReservationStateMachine.transition(res, outcome)
            except StateTransitionError as exc:
                raise BusinessRuleError(str(exc)) from exc

            product = self.product_service.require_product(res.product_id)
            now = datetime.now().isoformat(timespec="seconds")
            res.updated_at = now

            if outcome == ReservationStatus.CANCELLED:
                ProductStateMachine.transition(product, ProductStatus.ON_SHELF)
                product.updated_at = now
                self.db.save_product(product)
            elif outcome == ReservationStatus.COMPLETED:
                ProductStateMachine.transition(product, ProductStatus.SOLD)
                product.updated_at = now
                self.db.save_product(product)
                tx = TransactionRecord(
                    transaction_id=_new_id("txn"),
                    reservation_id=res.reservation_id,
                    product_id=product.product_id,
                    buyer_id=res.buyer_id,
                    seller_id=res.seller_id,
                    final_price=product.price,
                    completed_at=now,
                )
                self.db.save_transaction(tx)

            self.db.save_reservation(res)
            self.db.append_log(
                admin_id,
                "RESOLVE_DISPUTE",
                "RESERVATION",
                res.reservation_id,
                f"outcome={outcome.value}",
            )
            return res

    def _require_reservation(self, reservation_id: str) -> Reservation:
        res = self.db.get_reservation(reservation_id)
        if not res:
            raise BusinessRuleError(f"Reservation '{reservation_id}' not found.")
        return res

    # --- M7: Product Chat ---

    def start_or_get_session(self, buyer_id: str, product_id: str) -> ChatSession:
        """Opens a product-bound ChatSession between buyer and seller (Use Case U4)."""
        buyer = self.user_service.require_active_user(buyer_id)
        product = self.product_service.require_product(product_id)
        if product.seller_id == buyer.user_id:
            raise BusinessRuleError("Seller cannot open a buyer chat with themselves.")
        return self.db.get_or_create_chat_session(
            session_id=_new_id("cht"),
            product_id=product.product_id,
            buyer_id=buyer.user_id,
            seller_id=product.seller_id,
        )

    def send_chat_message(
        self,
        sender_id: str,
        product_id: str,
        buyer_id: str,
        message_type: MessageType = MessageType.TEXT,
        content: str = "",
        image_url: str = "",
    ) -> ChatMessage:
        """Sends a text or image message inside a product ChatSession."""
        sender = self.user_service.require_active_user(sender_id)
        product = self.product_service.require_product(product_id)
        if sender.user_id not in {buyer_id, product.seller_id}:
            raise BusinessRuleError("Sender is not a participant in this chat session.")

        session = self.db.get_or_create_chat_session(
            session_id=_new_id("cht"),
            product_id=product.product_id,
            buyer_id=buyer_id,
            seller_id=product.seller_id,
        )
        msg = ChatMessage(
            message_id=_new_id("msg"),
            session_id=session.session_id,
            sender_id=sender.user_id,
            message_type=message_type,
            content=content.strip(),
            image_url=image_url.strip(),
        )
        try:
            msg.send()
        except ValueError as exc:
            raise BusinessRuleError(str(exc)) from exc

        self.db.save_chat_message(msg)
        return msg


# ==================== Component 4: Platform Operation Service (M8) ====================

class AdminService:
    """Implements M8 (Log & Statistics) for Platform Administration (Use Case A5)."""

    def __init__(self, db: DatabaseManager, user_service: UserService) -> None:
        self.db = db
        self.user_service = user_service

    def get_platform_statistics(self, admin_id: str) -> dict[str, object]:
        """Computes platform-wide metrics across users, products, and completed trades."""
        self.user_service.require_admin(admin_id)
        users = self.db.list_users()
        products = self.db.list_products()
        transactions = self.db.list_transactions()

        status_counts: dict[str, int] = {status.value: 0 for status in ProductStatus}
        for prod in products:
            status_counts[prod.status.value] += 1

        total_gmv = sum((tx.final_price for tx in transactions), Decimal("0.00"))
        return {
            "total_users": len(users),
            "active_users": sum(1 for u in users if u.account_status == AccountStatus.ACTIVE),
            "total_products": len(products),
            "products_by_status": status_counts,
            "completed_trades": len(transactions),
            "total_trade_volume": str(total_gmv),
        }

    def get_recent_logs(self, admin_id: str, limit: int = 30) -> list[dict[str, str]]:
        """Returns recent operation audit logs."""
        self.user_service.require_admin(admin_id)
        return self.db.list_logs(limit=limit)
