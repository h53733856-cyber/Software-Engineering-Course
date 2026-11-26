"""SQLite persistence layer supporting atomic transactions and UML Sequence locking."""

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import sqlite3
import threading
from typing import Iterator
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
    ReviewResult,
    RevisionStatus,
    TransactionRecord,
    User,
    UserRole,
)


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    student_id TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    account_status TEXT NOT NULL,
    display_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY,
    seller_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    price TEXT NOT NULL,
    status TEXT NOT NULL,
    prior_status_before_removal TEXT,
    locked_for_review INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (seller_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS product_revisions (
    revision_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    proposed_title TEXT NOT NULL,
    proposed_description TEXT NOT NULL,
    proposed_category TEXT NOT NULL,
    proposed_price TEXT NOT NULL,
    status TEXT NOT NULL,
    reviewer_note TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS product_reviews (
    review_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    admin_id TEXT NOT NULL,
    result TEXT,
    rejection_reason TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (admin_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS appeals (
    appeal_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    admin_note TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (seller_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    buyer_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    request_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    dispute_reason TEXT NOT NULL,
    buyer_confirmed_no_trade INTEGER NOT NULL DEFAULT 0,
    seller_confirmed_no_trade INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (buyer_id) REFERENCES users(user_id),
    FOREIGN KEY (seller_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS transaction_records (
    transaction_id TEXT PRIMARY KEY,
    reservation_id TEXT NOT NULL UNIQUE,
    product_id TEXT NOT NULL,
    buyer_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    final_price TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    FOREIGN KEY (reservation_id) REFERENCES reservations(reservation_id)
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    buyer_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(product_id, buyer_id, seller_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (buyer_id) REFERENCES users(user_id),
    FOREIGN KEY (seller_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    message_type TEXT NOT NULL,
    content TEXT NOT NULL,
    image_url TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES chat_sessions(session_id),
    FOREIGN KEY (sender_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS operation_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class DatabaseManager:
    """Encapsulates SQLite storage, row mapping, and atomic write transactions."""

    def __init__(self, db_path: str = "campus_trade.db") -> None:
        self.db_path = db_path
        self._tx_lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.init_schema()

    def init_schema(self) -> None:
        """Creates all UML-mapped tables if they do not exist."""
        with self._tx_lock:
            self.conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        """Closes underlying SQLite connection."""
        with self._tx_lock:
            self.conn.close()

    @contextmanager
    def atomic_transaction(self) -> Iterator[sqlite3.Cursor]:
        """Provides an exclusive write lock transaction (matches Sequence Diagram lock).

        Combines an in-process reentrant mutex with SQLite BEGIN IMMEDIATE so concurrent
        reservation threads serialize safely without corrupting connection transaction state.
        """
        with self._tx_lock:
            cursor = self.conn.cursor()
            started_tx = False
            if not self.conn.in_transaction:
                cursor.execute("BEGIN IMMEDIATE")
                started_tx = True
            try:
                yield cursor
                if started_tx and self.conn.in_transaction:
                    cursor.execute("COMMIT")
            except Exception:
                if started_tx and self.conn.in_transaction:
                    cursor.execute("ROLLBACK")
                raise
            finally:
                cursor.close()

    # -------------------- User Mapping --------------------

    def save_user(self, user: User) -> None:
        """Inserts or updates a User record."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO users (
                    user_id, student_id, email, password_hash, role,
                    account_status, display_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    email = excluded.email,
                    password_hash = excluded.password_hash,
                    role = excluded.role,
                    account_status = excluded.account_status,
                    display_name = excluded.display_name
                """,
                (
                    user.user_id,
                    user.student_id,
                    user.email,
                    user.password_hash,
                    user.role.value,
                    user.account_status.value,
                    user.display_name,
                    user.created_at,
                ),
            )

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> User:
        return User(
            user_id=row["user_id"],
            student_id=row["student_id"],
            email=row["email"],
            password_hash=row["password_hash"],
            role=UserRole(row["role"]),
            account_status=AccountStatus(row["account_status"]),
            display_name=row["display_name"],
            created_at=row["created_at"],
        )

    def get_user_by_id(self, user_id: str) -> User | None:
        """Fetches a User by primary key."""
        with self._tx_lock:
            row = self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return self._row_to_user(row) if row else None

    def get_user_by_email(self, email: str) -> User | None:
        """Fetches a User by campus email."""
        with self._tx_lock:
            row = self.conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            return self._row_to_user(row) if row else None

    def list_users(self) -> list[User]:
        """Lists all registered users."""
        with self._tx_lock:
            rows = self.conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            return [self._row_to_user(r) for r in rows]

    # -------------------- Product & Audit Mapping --------------------

    def save_product(self, product: Product) -> None:
        """Inserts or updates a Product record."""
        prior_val = (
            product.prior_status_before_removal.value
            if product.prior_status_before_removal
            else None
        )
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO products (
                    product_id, seller_id, title, description, category, price,
                    status, prior_status_before_removal, locked_for_review, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    category = excluded.category,
                    price = excluded.price,
                    status = excluded.status,
                    prior_status_before_removal = excluded.prior_status_before_removal,
                    locked_for_review = excluded.locked_for_review,
                    updated_at = excluded.updated_at
                """,
                (
                    product.product_id,
                    product.seller_id,
                    product.title,
                    product.description,
                    product.category,
                    str(product.price),
                    product.status.value,
                    prior_val,
                    1 if product.locked_for_review else 0,
                    product.created_at,
                    product.updated_at,
                ),
            )

    @staticmethod
    def _row_to_product(row: sqlite3.Row) -> Product:
        prior_raw = row["prior_status_before_removal"]
        return Product(
            product_id=row["product_id"],
            seller_id=row["seller_id"],
            title=row["title"],
            description=row["description"],
            category=row["category"],
            price=Decimal(row["price"]),
            status=ProductStatus(row["status"]),
            prior_status_before_removal=ProductStatus(prior_raw) if prior_raw else None,
            locked_for_review=bool(row["locked_for_review"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_product(self, product_id: str) -> Product | None:
        """Fetches a Product by product_id."""
        with self._tx_lock:
            row = self.conn.execute(
                "SELECT * FROM products WHERE product_id = ?", (product_id,)
            ).fetchone()
            return self._row_to_product(row) if row else None

    def list_products(
        self,
        status: ProductStatus | None = None,
        seller_id: str | None = None,
        category: str | None = None,
        keyword: str | None = None,
    ) -> list[Product]:
        """Queries products with optional status, seller, category, and keyword filters."""
        clauses: list[str] = []
        params: list[str] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if seller_id is not None:
            clauses.append("seller_id = ?")
            params.append(seller_id)
        if category:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category.strip())
        if keyword:
            clauses.append("(LOWER(title) LIKE ? OR LOWER(description) LIKE ?)")
            pattern = f"%{keyword.strip().lower()}%"
            params.extend([pattern, pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._tx_lock:
            rows = self.conn.execute(
                f"SELECT * FROM products {where_sql} ORDER BY updated_at DESC",
                tuple(params),
            ).fetchall()
            return [self._row_to_product(r) for r in rows]

    def save_revision(self, rev: ProductRevision) -> None:
        """Persists a ProductRevision record."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO product_revisions (
                    revision_id, product_id, proposed_title, proposed_description,
                    proposed_category, proposed_price, status, reviewer_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(revision_id) DO UPDATE SET
                    status = excluded.status,
                    reviewer_note = excluded.reviewer_note
                """,
                (
                    rev.revision_id,
                    rev.product_id,
                    rev.proposed_title,
                    rev.proposed_description,
                    rev.proposed_category,
                    str(rev.proposed_price),
                    rev.status.value,
                    rev.reviewer_note,
                    rev.created_at,
                ),
            )

    def get_revision(self, revision_id: str) -> ProductRevision | None:
        """Fetches a ProductRevision by ID."""
        with self._tx_lock:
            row = self.conn.execute(
                "SELECT * FROM product_revisions WHERE revision_id = ?", (revision_id,)
            ).fetchone()
            if not row:
                return None
            return ProductRevision(
                revision_id=row["revision_id"],
                product_id=row["product_id"],
                proposed_title=row["proposed_title"],
                proposed_description=row["proposed_description"],
                proposed_category=row["proposed_category"],
                proposed_price=Decimal(row["proposed_price"]),
                status=RevisionStatus(row["status"]),
                reviewer_note=row["reviewer_note"],
                created_at=row["created_at"],
            )

    def save_review(self, review: ProductReview) -> None:
        """Persists a ProductReview decision record."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO product_reviews (
                    review_id, product_id, admin_id, result, rejection_reason, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    review.review_id,
                    review.product_id,
                    review.admin_id,
                    review.result.value if review.result else None,
                    review.rejection_reason,
                    review.reviewed_at,
                ),
            )

    def list_reviews_for_product(self, product_id: str) -> list[ProductReview]:
        """Returns review history for a product."""
        with self._tx_lock:
            rows = self.conn.execute(
                "SELECT * FROM product_reviews WHERE product_id = ? ORDER BY reviewed_at DESC",
                (product_id,),
            ).fetchall()
            return [
                ProductReview(
                    review_id=r["review_id"],
                    product_id=r["product_id"],
                    admin_id=r["admin_id"],
                    result=ReviewResult(r["result"]) if r["result"] else None,
                    rejection_reason=r["rejection_reason"],
                    reviewed_at=r["reviewed_at"],
                )
                for r in rows
            ]

    def save_appeal(self, appeal: Appeal) -> None:
        """Inserts or updates an Appeal record."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO appeals (
                    appeal_id, product_id, seller_id, reason, status, admin_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(appeal_id) DO UPDATE SET
                    status = excluded.status,
                    admin_note = excluded.admin_note
                """,
                (
                    appeal.appeal_id,
                    appeal.product_id,
                    appeal.seller_id,
                    appeal.reason,
                    appeal.status.value,
                    appeal.admin_note,
                    appeal.created_at,
                ),
            )

    def get_appeal(self, appeal_id: str) -> Appeal | None:
        """Fetches an Appeal by ID."""
        with self._tx_lock:
            row = self.conn.execute(
                "SELECT * FROM appeals WHERE appeal_id = ?", (appeal_id,)
            ).fetchone()
            if not row:
                return None
            return Appeal(
                appeal_id=row["appeal_id"],
                product_id=row["product_id"],
                seller_id=row["seller_id"],
                reason=row["reason"],
                status=AppealStatus(row["status"]),
                admin_note=row["admin_note"],
                created_at=row["created_at"],
            )

    # -------------------- Reservation, Transaction & Chat Mapping --------------------

    def save_reservation(self, res: Reservation) -> None:
        """Inserts or updates a Reservation record."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO reservations (
                    reservation_id, product_id, buyer_id, seller_id, request_key,
                    status, dispute_reason, buyer_confirmed_no_trade,
                    seller_confirmed_no_trade, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(reservation_id) DO UPDATE SET
                    status = excluded.status,
                    dispute_reason = excluded.dispute_reason,
                    buyer_confirmed_no_trade = excluded.buyer_confirmed_no_trade,
                    seller_confirmed_no_trade = excluded.seller_confirmed_no_trade,
                    updated_at = excluded.updated_at
                """,
                (
                    res.reservation_id,
                    res.product_id,
                    res.buyer_id,
                    res.seller_id,
                    res.request_key,
                    res.status.value,
                    res.dispute_reason,
                    1 if res.buyer_confirmed_no_trade else 0,
                    1 if res.seller_confirmed_no_trade else 0,
                    res.created_at,
                    res.updated_at,
                ),
            )

    @staticmethod
    def _row_to_reservation(row: sqlite3.Row) -> Reservation:
        return Reservation(
            reservation_id=row["reservation_id"],
            product_id=row["product_id"],
            buyer_id=row["buyer_id"],
            seller_id=row["seller_id"],
            request_key=row["request_key"],
            status=ReservationStatus(row["status"]),
            dispute_reason=row["dispute_reason"],
            buyer_confirmed_no_trade=bool(row["buyer_confirmed_no_trade"]),
            seller_confirmed_no_trade=bool(row["seller_confirmed_no_trade"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_reservation(self, reservation_id: str) -> Reservation | None:
        """Fetches a Reservation by ID."""
        with self._tx_lock:
            row = self.conn.execute(
                "SELECT * FROM reservations WHERE reservation_id = ?", (reservation_id,)
            ).fetchone()
            return self._row_to_reservation(row) if row else None

    def get_reservation_by_request_key(self, request_key: str) -> Reservation | None:
        """Fetches an existing Reservation using its idempotency requestKey."""
        with self._tx_lock:
            row = self.conn.execute(
                "SELECT * FROM reservations WHERE request_key = ?", (request_key,)
            ).fetchone()
            return self._row_to_reservation(row) if row else None

    def get_active_reservation_for_product(self, product_id: str) -> Reservation | None:
        """Returns the single non-terminal reservation for a product, if any."""
        with self._tx_lock:
            row = self.conn.execute(
                """
                SELECT * FROM reservations
                WHERE product_id = ? AND status NOT IN ('CANCELLED', 'COMPLETED')
                LIMIT 1
                """,
                (product_id,),
            ).fetchone()
            return self._row_to_reservation(row) if row else None

    def list_reservations_for_user(self, user_id: str) -> list[Reservation]:
        """Lists reservations where user acts as buyer or seller."""
        with self._tx_lock:
            rows = self.conn.execute(
                """
                SELECT * FROM reservations
                WHERE buyer_id = ? OR seller_id = ?
                ORDER BY updated_at DESC
                """,
                (user_id, user_id),
            ).fetchall()
            return [self._row_to_reservation(r) for r in rows]

    def save_transaction(self, tx: TransactionRecord) -> None:
        """Persists a completed TransactionRecord."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO transaction_records (
                    transaction_id, reservation_id, product_id, buyer_id,
                    seller_id, final_price, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx.transaction_id,
                    tx.reservation_id,
                    tx.product_id,
                    tx.buyer_id,
                    tx.seller_id,
                    str(tx.final_price),
                    tx.completed_at,
                ),
            )

    def list_transactions(self, user_id: str | None = None) -> list[TransactionRecord]:
        """Lists transaction records globally or filtered by participant user_id."""
        with self._tx_lock:
            if user_id:
                rows = self.conn.execute(
                    """
                    SELECT * FROM transaction_records
                    WHERE buyer_id = ? OR seller_id = ?
                    ORDER BY completed_at DESC
                    """,
                    (user_id, user_id),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM transaction_records ORDER BY completed_at DESC"
                ).fetchall()
            return [
                TransactionRecord(
                    transaction_id=r["transaction_id"],
                    reservation_id=r["reservation_id"],
                    product_id=r["product_id"],
                    buyer_id=r["buyer_id"],
                    seller_id=r["seller_id"],
                    final_price=Decimal(r["final_price"]),
                    completed_at=r["completed_at"],
                )
                for r in rows
            ]

    def get_or_create_chat_session(
        self,
        session_id: str,
        product_id: str,
        buyer_id: str,
        seller_id: str,
    ) -> ChatSession:
        """Finds an existing product chat session or creates a new one."""
        with self._tx_lock:
            row = self.conn.execute(
                """
                SELECT * FROM chat_sessions
                WHERE product_id = ? AND buyer_id = ? AND seller_id = ?
                """,
                (product_id, buyer_id, seller_id),
            ).fetchone()
            if row:
                session = ChatSession(
                    session_id=row["session_id"],
                    product_id=row["product_id"],
                    buyer_id=row["buyer_id"],
                    seller_id=row["seller_id"],
                    created_at=row["created_at"],
                )
            else:
                session = ChatSession(
                    session_id=session_id,
                    product_id=product_id,
                    buyer_id=buyer_id,
                    seller_id=seller_id,
                )
                self.conn.execute(
                    """
                    INSERT INTO chat_sessions (
                        session_id, product_id, buyer_id, seller_id, created_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        session.session_id,
                        session.product_id,
                        session.buyer_id,
                        session.seller_id,
                        session.created_at,
                    ),
                )
            session.messages = self.list_chat_messages(session.session_id)
            return session

    def save_chat_message(self, msg: ChatMessage) -> None:
        """Persists a ChatMessage inside its parent session."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, session_id, sender_id, message_type, content, image_url, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg.message_id,
                    msg.session_id,
                    msg.sender_id,
                    msg.message_type.value,
                    msg.content,
                    msg.image_url,
                    msg.sent_at,
                ),
            )

    def list_chat_messages(self, session_id: str) -> list[ChatMessage]:
        """Loads all messages belonging to a ChatSession."""
        with self._tx_lock:
            rows = self.conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY sent_at ASC",
                (session_id,),
            ).fetchall()
            return [
                ChatMessage(
                    message_id=r["message_id"],
                    session_id=r["session_id"],
                    sender_id=r["sender_id"],
                    message_type=MessageType(r["message_type"]),
                    content=r["content"],
                    image_url=r["image_url"],
                    sent_at=r["sent_at"],
                )
                for r in rows
            ]

    def append_log(
        self,
        actor_id: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str = "",
    ) -> None:
        """Appends an immutable operation audit log entry (Module M8)."""
        with self._tx_lock:
            self.conn.execute(
                """
                INSERT INTO operation_logs (
                    actor_id, action, target_type, target_id, detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    actor_id,
                    action,
                    target_type,
                    target_id,
                    detail,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )

    def list_logs(self, limit: int = 50) -> list[dict[str, str]]:
        """Retrieves recent audit logs for Platform Administration."""
        with self._tx_lock:
            rows = self.conn.execute(
                "SELECT * FROM operation_logs ORDER BY log_id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
