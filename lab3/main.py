"""Interactive CLI desktop application for the Campus Second-Hand Trading System."""

from decimal import Decimal, InvalidOperation
import uuid
from campus_trade.database import DatabaseManager
from campus_trade.models import (
    AccountStatus,
    MessageType,
    ProductStatus,
    ReservationStatus,
    User,
    UserRole,
)
from campus_trade.services import (
    AdminService,
    BusinessRuleError,
    ProductService,
    TradeService,
    UserService,
)


class CampusTradingCLI:
    """Menu-driven console application covering Campus User and Admin Use Cases."""

    def __init__(self, db_path: str = "campus_trade.db") -> None:
        self.db = DatabaseManager(db_path)
        self.user_service = UserService(self.db)
        self.product_service = ProductService(self.db, self.user_service)
        self.trade_service = TradeService(self.db, self.user_service, self.product_service)
        self.admin_service = AdminService(self.db, self.user_service)
        self.current_user: User | None = None
        self._seed_demo_data_if_empty()

    def _seed_demo_data_if_empty(self) -> None:
        """Populates initial demo accounts and listings when database is brand new."""
        if self.db.list_users():
            return
        admin = self.user_service.register_user(
            "ADMIN001", "admin@campus.edu.cn", "admin123", "Platform Admin",
            role=UserRole.ADMINISTRATOR, auto_verify=True,
        )
        alice = self.user_service.register_user(
            "20260001", "alice@campus.edu.cn", "alice123", "Alice (Seller)",
            auto_verify=True,
        )
        self.user_service.register_user(
            "20260002", "bob@campus.edu.cn", "bob123", "Bob (Buyer)",
            auto_verify=True,
        )
        p1 = self.product_service.create_draft(
            alice.user_id,
            "Introduction to Algorithms (4th Ed.)",
            "Clean hardcover textbook, almost no highlights.",
            "Books",
            "45.00",
        )
        self.product_service.submit_for_review(alice.user_id, p1.product_id)
        self.product_service.review_product(admin.user_id, p1.product_id, approved=True)

        p2 = self.product_service.create_draft(
            alice.user_id,
            "Logitech MX Master 3S Wireless Mouse",
            "Works great, includes USB receiver and charging cable.",
            "Electronics",
            "260.00",
        )
        self.product_service.submit_for_review(alice.user_id, p2.product_id)
        self.product_service.review_product(admin.user_id, p2.product_id, approved=True)

    def run(self) -> None:
        """Starts the interactive command loop."""
        print("=" * 64)
        print("  Campus Second-Hand Trading System (UML-Driven Implementation)")
        print("=" * 64)
        print("Demo accounts (password): alice@campus.edu.cn (alice123),")
        print("  bob@campus.edu.cn (bob123), admin@campus.edu.cn (admin123)")

        try:
            while True:
                if self.current_user is None:
                    if not self._guest_menu():
                        break
                elif self.current_user.role == UserRole.ADMINISTRATOR:
                    self._admin_menu()
                else:
                    self._campus_user_menu()
        finally:
            self.db.close()
            print("Goodbye!")

    def _guest_menu(self) -> bool:
        print("\n[Guest Menu] 1. Login | 2. Register Campus Account | 0. Exit")
        choice = input("Select > ").strip()
        if choice == "0":
            return False
        if choice == "1":
            email = input("Campus Email: ").strip()
            pwd = input("Password: ").strip()
            try:
                self.current_user = self.user_service.authenticate(email, pwd)
                print(f"Welcome, {self.current_user.display_name} [{self.current_user.role.value}]")
            except BusinessRuleError as exc:
                print(f"[Error] {exc}")
        elif choice == "2":
            sid = input("Student ID: ").strip()
            email = input("Campus Email (.edu / .edu.cn): ").strip()
            name = input("Display Name: ").strip()
            pwd = input("Password (min 6 chars): ").strip()
            try:
                user = self.user_service.register_user(sid, email, pwd, name, auto_verify=True)
                print(f"Registered & verified! Your user_id is {user.user_id}. Please login.")
            except BusinessRuleError as exc:
                print(f"[Error] {exc}")
        return True

    def _campus_user_menu(self) -> None:
        assert self.current_user is not None
        print(f"\n[Campus User: {self.current_user.display_name} ({self.current_user.user_id})]")
        print("1. Browse & Search On-Shelf Products (U2)")
        print("2. Create & Submit Product Listing (U3)")
        print("3. Manage My Listings / Revise / Appeal (U3)")
        print("4. Contact Seller / View Product Chat (U4)")
        print("5. Reserve a Product (U5)")
        print("6. Manage Reservations & Confirm Trade (U5/U6)")
        print("7. Personal Center Summary (U7)")
        print("9. Logout")
        choice = input("Select > ").strip()

        handlers = {
            "1": self._handle_browse,
            "2": self._handle_publish,
            "3": self._handle_manage_listings,
            "4": self._handle_chat,
            "5": self._handle_reserve,
            "6": self._handle_reservations,
            "7": self._handle_personal_center,
        }
        try:
            if choice == "9":
                self.current_user = None
            elif choice in handlers:
                handlers[choice]()
        except (BusinessRuleError, InvalidOperation, ValueError) as exc:
            print(f"[Error] {exc}")

    def _admin_menu(self) -> None:
        assert self.current_user is not None
        print(f"\n[Administrator: {self.current_user.display_name}]")
        print("1. Review Pending Product Submissions (A1)")
        print("2. Violation Removal & Appeal Handling (A2)")
        print("3. Manage User Accounts (A3)")
        print("4. Resolve Disputed Reservations (A4)")
        print("5. View Platform Statistics & Logs (A5)")
        print("9. Logout")
        choice = input("Select > ").strip()

        handlers = {
            "1": self._admin_review_products,
            "2": self._admin_violation_and_appeals,
            "3": self._admin_manage_users,
            "4": self._admin_resolve_dispute,
            "5": self._admin_view_stats,
        }
        try:
            if choice == "9":
                self.current_user = None
            elif choice in handlers:
                handlers[choice]()
        except (BusinessRuleError, ValueError) as exc:
            print(f"[Error] {exc}")

    def _admin_review_products(self) -> None:
        assert self.current_user is not None
        pending = self.db.list_products(status=ProductStatus.PENDING_REVIEW)
        if not pending:
            print("No products pending review.")
            return
        for prod in pending:
            print(f"- {prod.product_id}: {prod.title} | ¥{prod.price} | {prod.category}")
        pid = input("Product ID to review: ").strip()
        decision = input("Approve? (y/n): ").strip().lower() == "y"
        reason = "" if decision else input("Rejection reason: ").strip()
        self.product_service.review_product(self.current_user.user_id, pid, decision, reason)
        print("Review recorded.")

    def _admin_violation_and_appeals(self) -> None:
        assert self.current_user is not None
        sub = input("1. Remove ON_SHELF for violation | 2. Handle Appeal > ").strip()
        if sub == "1":
            pid = input("Product ID: ").strip()
            reason = input("Violation reason: ").strip()
            self.product_service.remove_for_violation(self.current_user.user_id, pid, reason)
            print("Product removed for violation.")
        elif sub == "2":
            aid = input("Appeal ID: ").strip()
            ok = input("Approve appeal? (y/n): ").strip().lower() == "y"
            note = input("Admin note: ").strip()
            self.product_service.handle_appeal(self.current_user.user_id, aid, ok, note)
            print("Appeal processed.")

    def _admin_manage_users(self) -> None:
        assert self.current_user is not None
        for usr in self.db.list_users():
            print(
                f"- {usr.user_id} | {usr.email} | {usr.role.value} | "
                f"{usr.account_status.value}"
            )
        uid = input("Target User ID: ").strip()
        st = input("New Status (ACTIVE / DISABLED): ").strip().upper()
        self.user_service.set_account_status(self.current_user.user_id, uid, AccountStatus(st))
        print("User status updated.")

    def _admin_resolve_dispute(self) -> None:
        assert self.current_user is not None
        rid = input("Disputed Reservation ID: ").strip()
        out = input("Outcome (CANCELLED / CONFIRMED / COMPLETED): ").strip().upper()
        self.trade_service.resolve_dispute(
            self.current_user.user_id, rid, ReservationStatus(out)
        )
        print("Dispute resolved.")

    def _admin_view_stats(self) -> None:
        assert self.current_user is not None
        stats = self.admin_service.get_platform_statistics(self.current_user.user_id)
        print("Statistics:", stats)
        for log in self.admin_service.get_recent_logs(self.current_user.user_id, limit=10):
            print(
                f"  [{log['created_at']}] {log['actor_id']} -> "
                f"{log['action']} ({log['target_id']})"
            )

    def _handle_browse(self) -> None:
        cat = input("Filter Category (Enter for all): ").strip() or None
        kw = input("Search Keyword (Enter for all): ").strip() or None
        items = self.product_service.browse_on_shelf(category=cat, keyword=kw)
        if not items:
            print("No matching ON_SHELF products found.")
            return
        for item in items:
            print(
                f"  [{item.product_id}] {item.title} | ¥{item.price} | "
                f"Cat: {item.category} | Seller: {item.seller_id}"
            )

    def _handle_publish(self) -> None:
        assert self.current_user is not None
        title = input("Title: ").strip()
        desc = input("Description: ").strip()
        cat = input("Category: ").strip()
        price = Decimal(input("Price: ").strip())
        prod = self.product_service.create_draft(
            self.current_user.user_id, title, desc, cat, price
        )
        if input("Submit for admin review now? (y/n): ").strip().lower() == "y":
            prod = self.product_service.submit_for_review(
                self.current_user.user_id, prod.product_id
            )
        print(f"Product {prod.product_id} status: {prod.status.value}")

    def _handle_manage_listings(self) -> None:
        assert self.current_user is not None
        mine = self.db.list_products(seller_id=self.current_user.user_id)
        for prod in mine:
            print(
                f"  [{prod.product_id}] {prod.title} | ¥{prod.price} | "
                f"Status: {prod.status.value}"
            )
        print("Actions: 1. Submit Draft | 2. Take Down | 3. Relist | 4. Submit Appeal")
        act = input("Action > ").strip()
        if act not in {"1", "2", "3", "4"}:
            return
        pid = input("Product ID: ").strip()
        if act == "1":
            self.product_service.submit_for_review(self.current_user.user_id, pid)
        elif act == "2":
            self.product_service.take_down_product(self.current_user.user_id, pid)
        elif act == "3":
            self.product_service.relist_product(self.current_user.user_id, pid)
        elif act == "4":
            reason = input("Appeal Reason: ").strip()
            apl = self.product_service.submit_appeal(self.current_user.user_id, pid, reason)
            print(f"Appeal submitted: {apl.appeal_id}")
        print("Listing updated.")

    def _handle_chat(self) -> None:
        assert self.current_user is not None
        pid = input("Product ID: ").strip()
        prod = self.product_service.require_product(pid)
        buyer_id = (
            self.current_user.user_id
            if self.current_user.user_id != prod.seller_id
            else input("Buyer User ID: ").strip()
        )
        session = self.db.get_or_create_chat_session(
            f"cht_{uuid.uuid4().hex[:8]}", pid, buyer_id, prod.seller_id
        )
        for msg in session.messages:
            body = msg.content or msg.image_url
            print(f"  [{msg.sent_at}] {msg.sender_id} ({msg.message_type.value}): {body}")
        text = input("Send text message (Enter to skip): ").strip()
        if text:
            self.trade_service.send_chat_message(
                self.current_user.user_id, pid, buyer_id, MessageType.TEXT, content=text
            )
            print("Message sent.")

    def _handle_reserve(self) -> None:
        assert self.current_user is not None
        pid = input("Product ID to reserve: ").strip()
        raw_key = input("Idempotency Request Key (Enter for auto): ").strip()
        key = raw_key or f"req_{uuid.uuid4().hex[:8]}"
        res = self.trade_service.reserve_product(pid, self.current_user.user_id, key)
        print(f"Result: {res.message}")
        if res.reservation:
            print(f"Reservation ID: {res.reservation.reservation_id}")

    def _handle_reservations(self) -> None:
        assert self.current_user is not None
        items = self.db.list_reservations_for_user(self.current_user.user_id)
        for res in items:
            print(
                f"  [{res.reservation_id}] Product={res.product_id} | Buyer={res.buyer_id} | "
                f"Seller={res.seller_id} | Status={res.status.value}"
            )
        print(
            "Actions: 1. Seller Confirm | 2. Seller Reject | 3. Buyer Cancel | "
            "4. Buyer Confirm Trade | 5. Raise Dispute"
        )
        act = input("Action > ").strip()
        if act not in {"1", "2", "3", "4", "5"}:
            return
        rid = input("Reservation ID: ").strip()
        if act == "1":
            self.trade_service.seller_respond_reservation(self.current_user.user_id, rid, True)
        elif act == "2":
            self.trade_service.seller_respond_reservation(self.current_user.user_id, rid, False)
        elif act == "3":
            self.trade_service.buyer_cancel_reservation(self.current_user.user_id, rid)
        elif act == "4":
            tx = self.trade_service.confirm_trade_completed(self.current_user.user_id, rid)
            print(f"Trade completed! Transaction ID: {tx.transaction_id}")
        elif act == "5":
            reason = input("Dispute reason: ").strip()
            self.trade_service.raise_dispute(
                self.current_user.user_id, rid, reason, timeout_met=True
            )
        print("Reservation updated.")

    def _handle_personal_center(self) -> None:
        assert self.current_user is not None
        summary = self.user_service.get_personal_center_summary(self.current_user.user_id)
        print(f"My Listings: {len(summary['my_products'])}")
        print(f"My Reservations: {len(summary['my_reservations'])}")
        print(f"Completed Transactions: {len(summary['my_transactions'])}")


if __name__ == "__main__":
    CampusTradingCLI().run()
