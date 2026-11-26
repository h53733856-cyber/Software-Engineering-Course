"""Comprehensive unit tests, concurrency tests, and simulated user workflow tests."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
import tempfile
import unittest
from campus_trade.database import DatabaseManager
from campus_trade.models import (
    AppealStatus,
    MessageType,
    ProductStatus,
    ReservationStatus,
    ReviewResult,
    RevisionStatus,
    UserRole,
)
from campus_trade.services import (
    AdminService,
    BusinessRuleError,
    ProductService,
    TradeService,
    UserService,
)
from campus_trade.state_machine import (
    ProductStateMachine,
    ReservationStateMachine,
    StateTransitionError,
)


class BaseCampusTradeTest(unittest.TestCase):
    """Provides an isolated temporary SQLite database and initialized services per test."""

    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(prefix="campus_trade_test_", suffix=".db")
        os.close(fd)
        self.db = DatabaseManager(self.db_path)
        self.user_svc = UserService(self.db)
        self.product_svc = ProductService(self.db, self.user_svc)
        self.trade_svc = TradeService(self.db, self.user_svc, self.product_svc)
        self.admin_svc = AdminService(self.db, self.user_svc)

        self.admin = self.user_svc.register_user(
            "ADM01", "admin@nju.edu.cn", "AdminPass123", "System Admin",
            role=UserRole.ADMINISTRATOR, auto_verify=True,
        )
        self.seller = self.user_svc.register_user(
            "241220001", "seller@nju.edu.cn", "SellerPass123", "Alice",
            auto_verify=True,
        )
        self.buyer = self.user_svc.register_user(
            "241220002", "buyer@nju.edu.cn", "BuyerPass123", "Bob",
            auto_verify=True,
        )

    def tearDown(self) -> None:
        self.db.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)


class TestStateMachines(BaseCampusTradeTest):
    """Tests UML State Diagram transitions and guard conditions."""

    def test_product_lifecycle_happy_and_illegal_paths(self) -> None:
        """Verifies valid 7-state product transitions and blocks illegal shortcuts."""
        prod = self.product_svc.create_draft(
            self.seller.user_id, "iPad Air 5", "64GB WiFi", "Electronics", "2800.00"
        )
        self.assertEqual(prod.status, ProductStatus.DRAFT)

        # Illegal shortcut: DRAFT -> ON_SHELF without admin review
        with self.assertRaises(StateTransitionError):
            ProductStateMachine.transition(prod, ProductStatus.ON_SHELF, seller=self.seller)

        # Submit -> Approve -> Off Shelf -> Relist
        ProductStateMachine.transition(prod, ProductStatus.PENDING_REVIEW, seller=self.seller)
        self.assertTrue(prod.locked_for_review)

        ProductStateMachine.transition(prod, ProductStatus.ON_SHELF, seller=self.seller)
        self.assertFalse(prod.locked_for_review)

        ProductStateMachine.transition(prod, ProductStatus.OFF_SHELF, seller=self.seller)
        self.assertEqual(prod.status, ProductStatus.OFF_SHELF)

        ProductStateMachine.transition(prod, ProductStatus.ON_SHELF, seller=self.seller)
        self.assertEqual(prod.status, ProductStatus.ON_SHELF)

    def test_violation_removal_and_appeal_guard(self) -> None:
        """Verifies appeal recovery succeeds only when prior status was ON_SHELF."""
        prod = self.product_svc.create_draft(
            self.seller.user_id, "Calculus Notes", "Full semester notes", "Books", "25.00"
        )
        self.product_svc.submit_for_review(self.seller.user_id, prod.product_id)
        self.product_svc.review_product(self.admin.user_id, prod.product_id, approved=True)

        removed = self.product_svc.remove_for_violation(
            self.admin.user_id, prod.product_id, "Suspected copyright scan"
        )
        self.assertEqual(removed.status, ProductStatus.VIOLATION_REMOVED)
        self.assertEqual(removed.prior_status_before_removal, ProductStatus.ON_SHELF)

        appeal = self.product_svc.submit_appeal(
            self.seller.user_id, prod.product_id, "Original handwritten notes by myself"
        )
        resolved = self.product_svc.handle_appeal(
            self.admin.user_id, appeal.appeal_id, approved=True, admin_note="Verified original"
        )
        self.assertEqual(resolved.status, AppealStatus.APPROVED)
        restored = self.product_svc.require_product(prod.product_id)
        self.assertEqual(restored.status, ProductStatus.ON_SHELF)

    def test_reservation_state_guards(self) -> None:
        """Verifies reservation state machine guards for mutual cancel and disputes."""
        prod = self.product_svc.create_draft(
            self.seller.user_id, "Desk Lamp", "LED eye-care lamp", "Dorm", "35.00"
        )
        self.product_svc.submit_for_review(self.seller.user_id, prod.product_id)
        self.product_svc.review_product(self.admin.user_id, prod.product_id, approved=True)

        res_out = self.trade_svc.reserve_product(prod.product_id, self.buyer.user_id, "key-guard-1")
        assert res_out.reservation is not None
        res = res_out.reservation
        self.trade_svc.seller_respond_reservation(self.seller.user_id, res.reservation_id, True)

        # Cannot cancel directly without mutual confirmation once CONFIRMED
        refreshed = self.db.get_reservation(res.reservation_id)
        assert refreshed is not None
        with self.assertRaises(StateTransitionError):
            ReservationStateMachine.transition(
                refreshed, ReservationStatus.CANCELLED, mutual_no_trade=False
            )

        # Cannot raise dispute if timeout is not met and seller is not disabled
        with self.assertRaises(StateTransitionError):
            ReservationStateMachine.transition(
                refreshed, ReservationStatus.PENDING_ADMIN, timeout_met=False, seller_disabled=False
            )


class TestActivityAndSequenceDiagrams(BaseCampusTradeTest):
    """Tests UML Activity Diagram review loop and UML Sequence Diagram atomic reservation."""

    def test_activity_diagram_reject_revise_resubmit_flow(self) -> None:
        """Simulates Seller draft -> Reject -> Unlock & Revise -> Resubmit -> Approve."""
        draft = self.product_svc.create_draft(
            self.seller.user_id, "Used Bike", "Good condition", "Transport", "180.00"
        )
        submitted = self.product_svc.submit_for_review(self.seller.user_id, draft.product_id)
        self.assertTrue(submitted.locked_for_review)

        # Editing while locked must fail
        with self.assertRaises(BusinessRuleError):
            self.product_svc.update_draft(
                self.seller.user_id, draft.product_id, "Used Bike", "Updated", "Transport", "170"
            )

        # Admin rejects -> unlocks for revision
        review1 = self.product_svc.review_product(
            self.admin.user_id,
            draft.product_id,
            approved=False,
            rejection_reason="Please specify frame size and brake condition",
        )
        self.assertEqual(review1.result, ReviewResult.REJECTED)

        unlocked = self.product_svc.require_product(draft.product_id)
        self.assertEqual(unlocked.status, ProductStatus.DRAFT)
        self.assertFalse(unlocked.locked_for_review)

        # Seller revises and resubmits
        self.product_svc.update_draft(
            self.seller.user_id,
            draft.product_id,
            "Giant ATX 660 Mountain Bike",
            "26-inch frame, disc brakes serviced this month",
            "Transport",
            "220.00",
        )
        self.product_svc.submit_for_review(self.seller.user_id, draft.product_id)
        review2 = self.product_svc.review_product(
            self.admin.user_id, draft.product_id, approved=True
        )
        self.assertEqual(review2.result, ReviewResult.APPROVED)
        self.assertEqual(
            self.product_svc.require_product(draft.product_id).status,
            ProductStatus.ON_SHELF,
        )

    def test_sequence_diagram_idempotency_and_concurrent_reservation(self) -> None:
        """Verifies requestKey idempotency and single-winner concurrency under contention."""
        prod = self.product_svc.create_draft(
            self.seller.user_id, "Switch OLED", "Includes dock and Joy-Cons", "Gaming", "1450.00"
        )
        self.product_svc.submit_for_review(self.seller.user_id, prod.product_id)
        self.product_svc.review_product(self.admin.user_id, prod.product_id, approved=True)

        # Create 6 competing buyers
        buyers = [
            self.user_svc.register_user(
                f"24122010{i}", f"comp{i}@nju.edu.cn", "Pass1234", f"Buyer{i}", auto_verify=True
            )
            for i in range(6)
        ]

        def attempt_reserve(idx_and_user: tuple[int, object]) -> bool:
            idx, usr = idx_and_user
            res = self.trade_svc.reserve_product(
                prod.product_id,
                usr.user_id,  # type: ignore[attr-defined]
                request_key=f"concurrent-req-{idx}",
            )
            return res.success and not res.idempotent_replay

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(attempt_reserve, enumerate(buyers)))

        # Exactly ONE buyer must win the atomic reservation
        self.assertEqual(sum(1 for ok in outcomes if ok), 1)
        self.assertEqual(
            self.product_svc.require_product(prod.product_id).status,
            ProductStatus.RESERVED,
        )

        # Duplicate requestKey replay from winning buyer returns existing reservation idempotently
        active = self.db.get_active_reservation_for_product(prod.product_id)
        assert active is not None
        replay = self.trade_svc.reserve_product(
            prod.product_id, active.buyer_id, request_key=active.request_key
        )
        self.assertTrue(replay.success)
        self.assertTrue(replay.idempotent_replay)
        self.assertEqual(replay.reservation.reservation_id, active.reservation_id)  # type: ignore[union-attr]


class TestSimulatedEndToEndWorkflow(BaseCampusTradeTest):
    """LLM-guided multi-role simulated user test covering all M1-M8 modules."""

    def test_full_campus_trading_scenario(self) -> None:
        """Simulates realistic end-to-end interactions across Buyer, Seller, and Admin."""
        # 1. Unverified user cannot publish before email verification
        new_student = self.user_svc.register_user(
            "241220099", "freshman@nju.edu.cn", "Fresh2026", "Charlie", auto_verify=False
        )
        with self.assertRaises(BusinessRuleError):
            self.product_svc.create_draft(
                new_student.user_id, "Keyboard", "Mechanical keyboard", "Electronics", "150"
            )
        self.user_svc.verify_campus_email(new_student.user_id)

        # 2. Seller publishes & gets approved, then submits an approved edit revision
        item = self.product_svc.create_draft(
            new_student.user_id, "Keychron K2", "Brown switches, RGB", "Electronics", "299.00"
        )
        self.product_svc.submit_for_review(new_student.user_id, item.product_id)
        self.product_svc.review_product(self.admin.user_id, item.product_id, approved=True)

        rev = self.product_svc.propose_revision(
            new_student.user_id,
            item.product_id,
            "Keychron K2 V2 (Hot-swappable)",
            "Brown switches, aluminum frame, extra keycaps",
            "Electronics",
            "280.00",
        )
        reviewed_rev = self.product_svc.review_revision(
            self.admin.user_id, rev.revision_id, approved=True, note="Price drop approved"
        )
        self.assertEqual(reviewed_rev.status, RevisionStatus.APPROVED)

        # 3. Buyer searches catalog & exchanges text + image messages with Seller
        results = self.product_svc.browse_on_shelf(category="Electronics", keyword="Keychron")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].price, Decimal("280.00"))

        self.trade_svc.send_chat_message(
            self.buyer.user_id,
            item.product_id,
            self.buyer.user_id,
            MessageType.TEXT,
            content="Hi! Can we meet at Xianlin Library tomorrow afternoon?",
        )
        self.trade_svc.send_chat_message(
            new_student.user_id,
            item.product_id,
            self.buyer.user_id,
            MessageType.IMAGE,
            image_url="https://campus-cdn.edu.cn/uploads/keychron_box.jpg",
        )
        session = self.trade_svc.start_or_get_session(self.buyer.user_id, item.product_id)
        self.assertEqual(len(session.messages), 2)

        # 4. Buyer reserves -> Seller confirms -> Buyer confirms offline trade completion
        reserve_res = self.trade_svc.reserve_product(
            item.product_id, self.buyer.user_id, request_key="sim-order-001"
        )
        self.assertTrue(reserve_res.success)
        assert reserve_res.reservation is not None

        self.trade_svc.seller_respond_reservation(
            new_student.user_id, reserve_res.reservation.reservation_id, accept=True
        )
        tx = self.trade_svc.confirm_trade_completed(
            self.buyer.user_id, reserve_res.reservation.reservation_id, final_price="275.00"
        )
        self.assertEqual(tx.final_price, Decimal("275.00"))
        self.assertEqual(
            self.product_svc.require_product(item.product_id).status,
            ProductStatus.SOLD,
        )

        # 5. Verify Personal Center (M5) and Admin Statistics/Logs (M8)
        buyer_summary = self.user_svc.get_personal_center_summary(self.buyer.user_id)
        self.assertEqual(len(buyer_summary["my_transactions"]), 1)  # type: ignore[arg-type]

        stats = self.admin_svc.get_platform_statistics(self.admin.user_id)
        self.assertEqual(stats["completed_trades"], 1)
        self.assertEqual(stats["total_trade_volume"], "275.00")
        logs = self.admin_svc.get_recent_logs(self.admin.user_id, limit=20)
        self.assertGreaterEqual(len(logs), 8)

    def test_dispute_escalation_and_admin_resolution(self) -> None:
        """Simulates a confirmed reservation encountering an offline dispute resolved by Admin."""
        item = self.product_svc.create_draft(
            self.seller.user_id, "Monitor 27-inch", "2K IPS 144Hz", "Electronics", "899.00"
        )
        self.product_svc.submit_for_review(self.seller.user_id, item.product_id)
        self.product_svc.review_product(self.admin.user_id, item.product_id, approved=True)

        res = self.trade_svc.reserve_product(item.product_id, self.buyer.user_id, "disp-req-1")
        assert res.reservation is not None
        rid = res.reservation.reservation_id
        self.trade_svc.seller_respond_reservation(self.seller.user_id, rid, accept=True)

        disputed = self.trade_svc.raise_dispute(
            self.buyer.user_id, rid, "Seller did not show up after 48h timeout", timeout_met=True
        )
        self.assertEqual(disputed.status, ReservationStatus.PENDING_ADMIN)

        resolved = self.trade_svc.resolve_dispute(
            self.admin.user_id, rid, ReservationStatus.CANCELLED
        )
        self.assertEqual(resolved.status, ReservationStatus.CANCELLED)
        self.assertEqual(
            self.product_svc.require_product(item.product_id).status,
            ProductStatus.ON_SHELF,
        )


if __name__ == "__main__":
    unittest.main()
