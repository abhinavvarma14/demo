from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    # Legacy compatibility: some deployed databases still have this column.
    # We keep it in sync with password_hash using hashed values only.
    password = Column(String, nullable=True)
    password_hash = Column(String, nullable=False)
    role = Column(String, default="user")
    phone_number = Column(String, nullable=True, index=True)
    hostel = Column(String, nullable=True)
    alternate_phone = Column(String, nullable=True)
    # Personal referral code, generated on first use. Set only by the server; there is no way to edit it.
    referral_code = Column(String, unique=True, index=True, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    uploads = relationship("Upload", back_populates="user", cascade="all, delete")
    cart_items = relationship("CartItem", back_populates="user", cascade="all, delete")
    orders = relationship("Order", back_populates="user", cascade="all, delete")
    support_threads = relationship("SupportThread", back_populates="user", cascade="all, delete")
    payment_attempts = relationship("PaymentAttempt", back_populates="user", cascade="all, delete-orphan")


class Book(Base):
    __tablename__ = "books"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    year = Column(String)
    is_active = Column(Boolean, default=True)
    requires_details = Column(Boolean, default=False)
    is_pinned = Column(Boolean, default=False)
    pdf_url = Column(String, nullable=True)
    pdf_public_id = Column(String, nullable=True)
    page_count = Column(Integer, nullable=True)

    options = relationship("BookOption", back_populates="book", cascade="all, delete")
    preview_pages = relationship("BookPreviewPage", back_populates="book", cascade="all, delete-orphan")
    cart_items = relationship("CartItem", back_populates="book")
    order_items = relationship("OrderItem", back_populates="book")


class BookOption(Base):
    __tablename__ = "book_options"

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False, index=True)
    mode = Column(String, nullable=False)
    print_type = Column(String, nullable=False)
    price = Column(Float, nullable=False)
    actual_price = Column(Float, nullable=True)
    max_copies = Column(Integer, default=15)

    book = relationship("Book", back_populates="options")


class BookPreviewPage(Base):
    __tablename__ = "book_preview_pages"
    __table_args__ = (UniqueConstraint("book_id", "page_number", name="uq_book_preview_page"),)

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)
    preview_url = Column(String, nullable=False)
    preview_public_id = Column(String, nullable=True)

    book = relationship("Book", back_populates="preview_pages")


class PrintPricing(Base):
    __tablename__ = "print_pricing"

    id = Column(Integer, primary_key=True, index=True)
    mode = Column(String, nullable=False)
    print_type = Column(String, nullable=False)
    price_per_page = Column(Float, nullable=False)
    actual_price_per_page = Column(Float, nullable=True)
    base_charge = Column(Float, default=0)
    actual_base_charge = Column(Float, nullable=True)
    is_active = Column(Boolean, default=True)


class Upload(Base):
    __tablename__ = "uploads"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    file_path = Column(String, nullable=True)
    stored_filename = Column(String, nullable=True)
    original_filename = Column(String, nullable=True)
    total_pages = Column(Integer, default=0)
    mode = Column(String, nullable=True)
    print_type = Column(String, nullable=True)
    copies = Column(Integer, default=1)
    calculated_price = Column(Float, default=0)
    vendor_total_cost = Column(Float, nullable=True)
    profit = Column(Float, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="uploads")
    cart_items = relationship("CartItem", back_populates="upload")
    order_items = relationship("OrderItem", back_populates="upload")


class CartItem(Base):
    __tablename__ = "cart_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_type = Column(String, nullable=False)
    reference_id = Column(Integer, nullable=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=True)
    upload_id = Column(Integer, ForeignKey("uploads.id"), nullable=True)
    mode = Column(String, nullable=True)
    print_type = Column(String, nullable=True)
    item_name = Column(String, nullable=True)
    quantity = Column(Integer, default=1)
    unit_price = Column(Float, default=0)
    calculated_price = Column(Float, default=0)
    total_price = Column(Float, default=0)
    vendor_unit_price = Column(Float, nullable=True)
    vendor_total_cost = Column(Float, nullable=True)
    profit = Column(Float, nullable=True)
    leave_date = Column(String, nullable=True)
    leave_to_date = Column(String, nullable=True)
    request_reason = Column(String, nullable=True)
    delivery_speed = Column(String, nullable=False, default="standard")
    delivery_price_per_book = Column(Float, default=0)
    delivery_estimated = Column(String, nullable=True)
    delivery_total_charge = Column(Float, default=0)

    user = relationship("User", back_populates="cart_items")
    upload = relationship("Upload", back_populates="cart_items")
    book = relationship("Book", back_populates="cart_items")


class PrintBatch(Base):
    __tablename__ = "print_batches"

    id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(String, unique=True, index=True, nullable=False)
    status = Column(String, default="created", index=True)  # created, printing, ready_for_delivery, delivered
    total_orders = Column(Integer, default=0)
    total_revenue = Column(Float, default=0)
    total_vendor_cost = Column(Float, nullable=True)
    total_profit = Column(Float, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    printing_started_at = Column(DateTime, nullable=True)
    delivery_ready_at = Column(DateTime, nullable=True)

    orders = relationship("Order", back_populates="batch")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user_name = Column(String, nullable=True, index=True)
    phone_number = Column(String, nullable=True, index=True)
    college_id = Column(String, nullable=True, index=True)
    hostel = Column(String, nullable=True)
    delivery_type = Column(String, nullable=False)
    hostel_name = Column(String, nullable=True)
    block = Column(String, nullable=True)
    room_number = Column(String, nullable=True)
    delivery_address = Column(String, nullable=True)
    contact_number = Column(String, nullable=False)
    alternate_contact_number = Column(String, nullable=True)
    amount = Column(Float, default=0)
    total_amount = Column(Float, default=0)
    payment_status = Column(String, default="pending")
    payment_method = Column(String, default="UPI")
    utr = Column(String, nullable=True)
    utr_number = Column(String, nullable=True, index=True)
    transaction_id = Column(String, nullable=True, index=True)
    idempotency_key = Column(String, nullable=True, unique=True, index=True)
    payment_verification_key = Column(String, nullable=True, unique=True, index=True)
    fraud_flag = Column(Boolean, default=False)
    verification_notes = Column(String, nullable=True)
    status = Column(String, default="pending", index=True)
    unique_amount = Column(Float, nullable=True, index=True)
    subtotal_amount = Column(Float, default=0)
    coupon_code = Column(String, nullable=True, index=True)
    coupon_discount = Column(Float, default=0)
    vendor_total_cost = Column(Float, nullable=True)
    profit = Column(Float, nullable=True)
    batch_ref_id = Column(Integer, ForeignKey("print_batches.id"), nullable=True, index=True)
    printing_started_at = Column(DateTime, nullable=True)
    delivery_ready_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)
    payment_started_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # Payment verification audit trail. The original submission time is never overwritten, and a rejected
    # order keeps its UTR, transaction ID, amount and customer details untouched as evidence.
    payment_submitted_at = Column(DateTime, nullable=True)
    verified_at = Column(DateTime, nullable=True)
    verified_by = Column(String, nullable=True)
    rejected_at = Column(DateTime, nullable=True)
    rejected_by = Column(String, nullable=True)
    rejection_reason = Column(String, nullable=True)
    admin_notes = Column(String, nullable=True)
    # Referral wallet amount applied to this order, in integer paise (total_amount is what is left to pay).
    wallet_amount_paise = Column(Integer, default=0)
    delivery_upgrade_total = Column(Float, default=0)
    priority_fulfilment_status = Column(String, nullable=True, index=True)

    user = relationship("User", back_populates="orders")
    batch = relationship("PrintBatch", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete")
    payment_decisions = relationship("PaymentDecisionEvent", back_populates="order", cascade="all, delete-orphan")
    feedback = relationship("OrderFeedback", back_populates="order", uselist=False, cascade="all, delete-orphan")


class PaymentAttempt(Base):
    """A gateway checkout snapshot, kept separate from a fulfilment order until payment is verified."""

    __tablename__ = "payment_attempts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    idempotency_key = Column(String, nullable=False, unique=True, index=True)
    gateway = Column(String, nullable=False, default="cashfree")
    gateway_order_id = Column(String, nullable=False, unique=True, index=True)
    gateway_payment_id = Column(String, nullable=True, unique=True, index=True)
    payment_session_id = Column(String, nullable=True)
    amount = Column(Float, nullable=False)
    currency = Column(String, nullable=False, default="INR")
    status = Column(String, nullable=False, default="created", index=True)
    checkout_snapshot = Column(Text, nullable=False)
    finalized_order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, unique=True, index=True)
    processed_event_id = Column(String, nullable=True, unique=True, index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    paid_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="payment_attempts")


class PaymentDecisionEvent(Base):
    """Append-only audit trail for payment and operational order decisions."""

    __tablename__ = "payment_decision_events"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    actor_username = Column(String, nullable=False)
    actor_role = Column(String, nullable=False)
    event = Column(String, nullable=False, index=True)
    previous_status = Column(String, nullable=True)
    new_status = Column(String, nullable=False)
    reason = Column(String, nullable=True)
    notes = Column(String, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    order = relationship("Order", back_populates="payment_decisions")


class OrderFeedback(Base):
    __tablename__ = "order_feedback"
    __table_args__ = (UniqueConstraint("order_id", name="uq_order_feedback_order"),)

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    rating = Column(Integer, nullable=False)
    category = Column(String, nullable=True)
    comment = Column(String, nullable=True)
    status = Column(String, nullable=False, default="new", index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    order = relationship("Order", back_populates="feedback")
    user = relationship("User")


class GeneralFeedback(Base):
    """Feedback about BatPrint that is not tied to a particular order."""

    __tablename__ = "general_feedback"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    rating = Column(Integer, nullable=False)
    category = Column(String, nullable=True)
    comment = Column(String, nullable=True)
    status = Column(String, nullable=False, default="new", index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    user = relationship("User")


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    item_type = Column(String, nullable=False)
    reference_id = Column(Integer, nullable=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=True, index=True)
    upload_id = Column(Integer, ForeignKey("uploads.id"), nullable=True)
    item_name = Column(String, nullable=True)
    stored_filename = Column(String, nullable=True)
    original_filename = Column(String, nullable=True)
    total_pages = Column(Integer, nullable=True)
    mode = Column(String, nullable=True)
    print_type = Column(String, nullable=True)
    quantity = Column(Integer, default=1)
    unit_price = Column(Float, default=0)
    calculated_price = Column(Float, default=0)
    total_price = Column(Float, default=0)
    customer_unit_price = Column(Float, default=0)
    customer_total_price = Column(Float, default=0)
    vendor_unit_price = Column(Float, nullable=True)
    vendor_total_cost = Column(Float, nullable=True)
    profit = Column(Float, nullable=True)
    printed = Column(Boolean, default=False, index=True)
    leave_date = Column(String, nullable=True)
    leave_to_date = Column(String, nullable=True)
    request_reason = Column(String, nullable=True)
    delivery_speed = Column(String, nullable=False, default="standard")
    delivery_price_per_book = Column(Float, default=0)
    delivery_estimated = Column(String, nullable=True)
    delivery_total_charge = Column(Float, default=0)

    order = relationship("Order", back_populates="items")
    upload = relationship("Upload", back_populates="order_items")
    book = relationship("Book", back_populates="order_items")


class Coupon(Base):
    __tablename__ = "coupons"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, index=True, nullable=False)
    discount_type = Column(String, nullable=False)  # fixed, percentage
    discount_value = Column(Float, nullable=False)
    usage_type = Column(String, default="unlimited")  # unlimited, limited
    max_uses = Column(Integer, nullable=True)
    remaining_uses = Column(Integer, nullable=True)
    min_cart_value = Column(Float, default=0)
    max_cart_value = Column(Float, nullable=True)
    status = Column(String, default="active", index=True)  # active, inactive, expired, deleted
    total_uses = Column(Integer, default=0)
    revenue_generated = Column(Float, default=0)
    total_discount_given = Column(Float, default=0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    redemptions = relationship("CouponRedemption", back_populates="coupon", cascade="all, delete")


class CouponRedemption(Base):
    __tablename__ = "coupon_redemptions"

    id = Column(Integer, primary_key=True, index=True)
    coupon_id = Column(Integer, ForeignKey("coupons.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    code = Column(String, nullable=False, index=True)
    subtotal_amount = Column(Float, default=0)
    discount_amount = Column(Float, default=0)
    final_amount = Column(Float, default=0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    coupon = relationship("Coupon", back_populates="redemptions")


class SupportThread(Base):
    __tablename__ = "support_threads"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String, default="open")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    user = relationship("User", back_populates="support_threads")
    messages = relationship("SupportMessage", back_populates="thread", cascade="all, delete")


class SupportMessage(Base):
    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True, index=True)
    thread_id = Column(Integer, ForeignKey("support_threads.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    sender_role = Column(String, nullable=False)
    message = Column(String, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    thread = relationship("SupportThread", back_populates="messages")


class AppSetting(Base):
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, index=True, nullable=False)
    value = Column(String, nullable=True)


class Banner(Base):
    __tablename__ = "banners"

    id = Column(String, primary_key=True, index=True)
    image_url = Column(String, nullable=False)
    title = Column(String, nullable=True)
    subtitle = Column(String, nullable=True)
    link = Column(String, nullable=True)
    clickable = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Referral(Base):
    """One row per referred user: who invited them and how the reward for that invite ended up."""

    __tablename__ = "referrals"

    id = Column(Integer, primary_key=True, index=True)
    referrer_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # A user can only ever be referred once, and never by themselves (checked when the row is created).
    referred_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True, index=True)
    referral_code = Column(String, nullable=False, index=True)
    # pending -> (eligible ->) rewarded -> reversed, or rejected. Only the backend moves this.
    status = Column(String, nullable=False, default="pending", index=True)
    # The referred user's order that earned (or was considered for) the reward. Unique: one reward per order.
    qualifying_order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, unique=True)
    reward_paise = Column(Integer, nullable=True)  # snapshot of the configured reward at the moment it was credited
    review_note = Column(String, nullable=True)
    reviewed_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    credited_at = Column(DateTime, nullable=True)
    reversed_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)


class WalletTransaction(Base):
    """Append-only referral-wallet ledger. Balances are always calculated from these rows, never stored."""

    __tablename__ = "wallet_transactions"

    id = Column(Integer, primary_key=True, index=True)
    txn_ref = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    amount_paise = Column(Integer, nullable=False)  # always positive; `direction` says which way it moves
    direction = Column(String, nullable=False)  # credit | debit
    type = Column(String, nullable=False, index=True)  # referral_reward | reward_reversal | order_spend
    status = Column(String, nullable=False, default="posted", index=True)  # posted | held | released
    reason = Column(String, nullable=True)
    # Makes every credit/spend/reversal happen at most once, however many times a request is repeated.
    idempotency_key = Column(String, unique=True, nullable=False)
    referral_id = Column(Integer, ForeignKey("referrals.id"), nullable=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    created_by = Column(String, nullable=True)  # admin username for manual review actions
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
