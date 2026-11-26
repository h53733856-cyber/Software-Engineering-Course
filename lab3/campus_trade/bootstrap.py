"""Shared application container and demo dataset bootstrapper."""

from campus_trade.database import DatabaseManager
from campus_trade.models import UserRole
from campus_trade.services import (
    AdminService,
    ProductService,
    TradeService,
    UserService,
)


class AppContainer:
    """Wires repository and M1-M8 domain services for CLI and Web frontends."""

    def __init__(self, db_path: str = "campus_trade.db") -> None:
        self.db = DatabaseManager(db_path)
        self.user_service = UserService(self.db)
        self.product_service = ProductService(self.db, self.user_service)
        self.trade_service = TradeService(self.db, self.user_service, self.product_service)
        self.admin_service = AdminService(self.db, self.user_service)
        self.seed_demo_if_empty()

    def seed_demo_if_empty(self) -> None:
        """Populates initial demo users and approved listings when database is empty."""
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
