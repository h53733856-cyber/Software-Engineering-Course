"""M1–M8 integration via real services, SQLite, and state machines."""
from decimal import Decimal
import json
import unittest

from campus_trade.database import DatabaseManager
from campus_trade.models import MessageType, ProductStatus, UserRole
from campus_trade.services import AdminService, ProductService, TradeService, UserService


class TestTradeWorkflow(unittest.TestCase):
    def test_listing_to_trade_and_reports(self):
        db = DatabaseManager(":memory:")
        self.addCleanup(db.close)
        users = UserService(db)
        products = ProductService(db, users)
        trade = TradeService(db, users, products)
        admin = AdminService(db, users)
        seller = users.register_user("S1", "seller@campus.edu.cn", "Seller123", "Seller")
        buyer = users.register_user("B1", "buyer@campus.edu.cn", "Buyer123", "Buyer")
        reviewer = users.register_user(
            "A1", "admin@campus.edu.cn", "Admin123", "Admin",
            role=UserRole.ADMINISTRATOR, auto_verify=True,
        )
        users.verify_campus_email(seller.user_id)
        users.verify_campus_email(buyer.user_id)
        self.assertEqual(users.authenticate(buyer.email, "Buyer123").user_id, buyer.user_id)

        product = products.create_draft(seller.user_id, "Lab notebook", "Unused", "Books", "23.50")
        draft_hits = products.browse_on_shelf("Books", "notebook")
        self.assertEqual(draft_hits, [])
        submitted = products.submit_for_review(seller.user_id, product.product_id)
        self.assertTrue(submitted.locked_for_review)
        review = products.review_product(reviewer.user_id, product.product_id, approved=True)
        self.assertEqual(review.result.value, "APPROVED")
        listings = products.browse_on_shelf("Books", "notebook")
        self.assertEqual([(p.product_id, p.price) for p in listings], [(product.product_id, Decimal("23.50"))])

        trade.send_chat_message(
            buyer.user_id, product.product_id, buyer.user_id, MessageType.TEXT, "Meet at library?"
        )
        session = trade.start_or_get_session(buyer.user_id, product.product_id)
        messages = [message.content for message in session.messages]
        self.assertEqual(messages, ["Meet at library?"])

        reserve = trade.reserve_product(product.product_id, buyer.user_id, "lab4-req-1")
        self.assertTrue(reserve.success)
        self.assertIsNotNone(reserve.reservation)
        self.assertEqual(reserve.reservation.status.value, "WAITING_SELLER")
        reservation_id = reserve.reservation.reservation_id
        confirmed = trade.seller_respond_reservation(seller.user_id, reservation_id, True)
        self.assertEqual(confirmed.status.value, "CONFIRMED")
        transaction = trade.confirm_trade_completed(buyer.user_id, reservation_id, "21.25")

        saved_product = products.require_product(product.product_id)
        self.assertIs(saved_product.status, ProductStatus.SOLD)
        self.assertEqual(transaction.final_price, Decimal("21.25"))
        self.assertEqual(products.browse_on_shelf("Books", "notebook"), [])
        summary = users.get_personal_center_summary(buyer.user_id)
        stats = admin.get_platform_statistics(reviewer.user_id)
        self.assertEqual([t.transaction_id for t in summary["my_transactions"]], [transaction.transaction_id])

        actual = {
            "draft_hits": len(draft_hits),
            "review": review.result.value,
            "approved_hits": len(listings),
            "messages": messages,
            "reservation_status": db.get_reservation(reservation_id).status.value,
            "product_status": saved_product.status.value,
            "buyer_transactions": len(summary["my_transactions"]),
            "completed_trades": stats["completed_trades"],
            "total_trade_volume": stats["total_trade_volume"],
        }
        expected = {
            "draft_hits": 0,
            "review": "APPROVED",
            "approved_hits": 1,
            "messages": ["Meet at library?"],
            "reservation_status": "COMPLETED",
            "product_status": "SOLD",
            "buyer_transactions": 1,
            "completed_trades": 1,
            "total_trade_volume": "21.25",
        }
        print(json.dumps({"expected": expected, "actual": actual}, sort_keys=True))
        self.assertEqual(actual, expected)
