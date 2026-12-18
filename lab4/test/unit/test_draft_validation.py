"""Regression cases for draft validation at the application-service boundary."""
from decimal import Decimal
import unittest

from campus_trade.database import DatabaseManager
from campus_trade.models import Product, ProductStatus
from campus_trade.services import BusinessRuleError, ProductService, UserService


class TestDraftValidation(unittest.TestCase):
    def setUp(self):
        self.db = DatabaseManager(":memory:")
        self.addCleanup(self.db.close)
        users = UserService(self.db)
        self.products = ProductService(self.db, users)
        self.seller = users.register_user(
            "s", "seller@lab.edu.cn", "Test123", "Seller", auto_verify=True
        )

    def create(self, price="10", description="Condition"):
        return self.products.create_draft(
            self.seller.user_id, " Notebook ", description, " Books ", price
        )

    def test_create_requires_description(self):
        with self.assertRaisesRegex(BusinessRuleError, "description"):
            self.create(description=" \t ")
        self.assertEqual(self.db.list_products(), [])

    def test_update_requires_description_and_positive_price(self):
        draft = self.create()
        for description, price in ((" ", "10"), ("Condition", "-3"), ("Condition", "0")):
            with self.subTest(description=description, price=price):
                with self.assertRaises(BusinessRuleError):
                    self.products.update_draft(
                        self.seller.user_id, draft.product_id, "Changed", description, "Books", price
                    )
                saved = self.db.get_product(draft.product_id)
                self.assertEqual((saved.title, saved.description, saved.price),
                                 ("Notebook", "Condition", Decimal("10")))

    def test_malformed_and_nonfinite_prices_are_business_rejections(self):
        draft = self.create()
        for price in ("", "abc", "NaN", "sNaN", "Infinity", "-Infinity"):
            with self.subTest(price=price):
                with self.assertRaises(BusinessRuleError):
                    self.create(price=price)
                with self.assertRaises(BusinessRuleError):
                    self.products.update_draft(
                        self.seller.user_id, draft.product_id, "Notebook", "Condition", "Books", price
                    )
        self.assertEqual(len(self.db.list_products()), 1)

    def test_legacy_invalid_draft_must_be_corrected_before_submission(self):
        draft = Product("legacy", self.seller.user_id, "Notebook", "", "Books", Decimal("-3"))
        self.db.save_product(draft)
        with self.assertRaises(BusinessRuleError):
            self.products.submit_for_review(self.seller.user_id, draft.product_id)
        saved = self.db.get_product(draft.product_id)
        self.assertIs(saved.status, ProductStatus.DRAFT)
        self.assertFalse(saved.locked_for_review)

    def test_valid_draft_is_normalized_and_can_be_submitted(self):
        draft = self.create(price=Decimal("23.50"), description=" Condition ")
        self.assertEqual((draft.title, draft.description, draft.category, draft.price),
                         ("Notebook", "Condition", "Books", Decimal("23.50")))
        updated = self.products.update_draft(
            self.seller.user_id, draft.product_id, " Notebook ", " Revised ", " Books ", 21.25
        )
        self.assertEqual((updated.description, updated.price), ("Revised", Decimal("21.25")))
        submitted = self.products.submit_for_review(self.seller.user_id, draft.product_id)
        self.assertIs(submitted.status, ProductStatus.PENDING_REVIEW)
        self.assertTrue(submitted.locked_for_review)
