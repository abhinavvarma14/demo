from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    password: str = Field(min_length=1, max_length=128)
    referral_code: Optional[str] = Field(default=None, max_length=32)

    @field_validator("referral_code")
    @classmethod
    def normalize_referral_code(cls, value: Optional[str]):
        # Never block signup over a referral code: anything unusable is simply ignored.
        normalized = (value or "").strip().upper()
        return normalized if normalized.isalnum() else None

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str):
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Username is required")
        if not normalized.replace("_", "").isalnum():
            raise ValueError("Username must contain only letters, numbers, or underscores")
        return normalized

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str):
        if len(value.strip()) < 4:
            raise ValueError("Password must be at least 4 characters")
        return value


class UserLogin(BaseModel):
    username: str
    password: str


class BookCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    year: str = Field(min_length=2, max_length=20)
    requires_details: bool = False
    is_pinned: bool = False


class BookUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    year: Optional[str] = Field(default=None, min_length=2, max_length=20)
    is_active: Optional[bool] = None
    requires_details: Optional[bool] = None
    is_pinned: Optional[bool] = None


class BookOptionCreate(BaseModel):
    book_id: int
    mode: Optional[str] = None
    print_type: Optional[str] = None
    price: float = Field(gt=0)
    max_copies: int = Field(default=15, gt=0)

    @field_validator("mode")
    @classmethod
    def validate_mode(cls, value: Optional[str]):
        if value is None:
            return ""
        return value.strip()

    @field_validator("print_type")
    @classmethod
    def validate_print_type(cls, value: Optional[str]):
        if value is None:
            return ""
        normalized = value.strip().lower()
        if not normalized:
            return ""
        if normalized not in {"single", "double", "single_side", "double_side"}:
            raise ValueError("Print type must be single or double")
        return value


class BookOptionUpdate(BaseModel):
    mode: Optional[str] = None
    print_type: Optional[str] = None
    price: Optional[float] = Field(default=None, gt=0)
    max_copies: Optional[int] = Field(default=None, gt=0)

    @field_validator("print_type")
    @classmethod
    def validate_optional_print_type_value(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip().lower()
        if not normalized:
            return ""
        if normalized not in {"single", "double", "single_side", "double_side"}:
            raise ValueError("Print type must be single or double")
        return value


class CartItemCreate(BaseModel):
    item_type: str
    book_id: Optional[int] = None
    upload_id: Optional[int] = None
    stored_filename: Optional[str] = None
    total_pages: Optional[int] = None
    mode: Optional[str] = None
    print_type: Optional[str] = None
    quantity: int = Field(default=1, gt=0)
    leave_date: Optional[str] = None
    leave_to_date: Optional[str] = None
    request_reason: Optional[str] = None

    @field_validator("item_type")
    @classmethod
    def validate_item_type(cls, value: str):
        normalized = value.strip().lower()
        if normalized not in {"book", "pdf"}:
            raise ValueError("Item type must be book or pdf")
        return normalized

    @field_validator("mode")
    @classmethod
    def validate_optional_mode(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            return ""
        return normalized

    @field_validator("print_type")
    @classmethod
    def validate_optional_print_type(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in {"single", "double", "single_side", "double_side"}:
            raise ValueError("Print type must be single or double")
        return value

    @field_validator("leave_date")
    @classmethod
    def validate_leave_date(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("leave_to_date")
    @classmethod
    def validate_leave_to_date(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("request_reason")
    @classmethod
    def validate_request_reason(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) < 3:
            raise ValueError("Reason must be at least 3 characters")
        return normalized


class OrderCreate(BaseModel):
    user_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    college_id: Optional[str] = Field(default=None, max_length=80)
    delivery_type: Literal["hostel", "dayscholar"]
    hostel_name: Optional[str] = None
    block: Optional[str] = Field(default=None, max_length=80)
    room_number: Optional[str] = Field(default=None, max_length=40)
    delivery_address: Optional[str] = Field(default=None, max_length=300)
    contact_number: str = Field(min_length=10, max_length=10)
    alternate_contact_number: Optional[str] = None
    coupon_code: Optional[str] = Field(default=None, max_length=40)
    # Referral wallet money the customer wants to use, in rupees. The server validates it against the real balance.
    wallet_amount: Optional[float] = Field(default=None, ge=0, le=1000000)

    @field_validator("user_name")
    @classmethod
    def validate_user_name(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("Name is required")
        return normalized

    @field_validator("college_id")
    @classmethod
    def validate_college_id(cls, value: Optional[str]):
        normalized = (value or "").strip()
        if not normalized:
            raise ValueError("Student ID is required")
        return normalized

    @field_validator("hostel_name")
    @classmethod
    def validate_hostel_name(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("contact_number", "alternate_contact_number")
    @classmethod
    def validate_contact_number(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            return None
        if not normalized.isdigit() or len(normalized) != 10:
            raise ValueError("Contact number must contain exactly 10 digits")
        return normalized

    @field_validator("coupon_code")
    @classmethod
    def validate_order_coupon_code(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip().upper()
        return normalized or None


class CashfreeCheckoutStart(OrderCreate):
    """Checkout details only; totals are always calculated from the server-side cart."""
    pass


class ManagerOrderStatusUpdate(BaseModel):
    status: Literal[
        "order_confirmed",
        "printing_started",
        "printing_completed",
        "binding_packaging",
        "ready_for_delivery",
        "out_for_delivery",
        "delivered",
    ]
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: Optional[str]):
        return value.strip() if value and value.strip() else None


class CouponApply(BaseModel):
    code: str = Field(min_length=1, max_length=40)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str):
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Please enter a coupon code.")
        return normalized


class CouponCreate(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    discount_type: Literal["fixed", "percentage"]
    discount_value: float = Field(gt=0)
    usage_type: Literal["unlimited", "limited"] = "unlimited"
    max_uses: Optional[int] = Field(default=None, gt=0)
    min_cart_value: float = Field(default=0, ge=0)
    max_cart_value: Optional[float] = Field(default=None, gt=0)
    status: Literal["active", "inactive"] = "active"

    @field_validator("code")
    @classmethod
    def validate_coupon_code(cls, value: str):
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Coupon code is required")
        if not normalized.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Coupon code can contain letters, numbers, hyphen, or underscore")
        return normalized

    @field_validator("discount_value")
    @classmethod
    def validate_discount_value(cls, value: float):
        if value <= 0:
            raise ValueError("Discount value must be greater than zero")
        return value


class CouponUpdate(BaseModel):
    code: Optional[str] = Field(default=None, min_length=3, max_length=40)
    discount_type: Optional[Literal["fixed", "percentage"]] = None
    discount_value: Optional[float] = Field(default=None, gt=0)
    usage_type: Optional[Literal["unlimited", "limited"]] = None
    max_uses: Optional[int] = Field(default=None, gt=0)
    min_cart_value: Optional[float] = Field(default=None, ge=0)
    max_cart_value: Optional[float] = Field(default=None, gt=0)
    status: Optional[Literal["active", "inactive", "expired"]] = None

    @field_validator("code")
    @classmethod
    def validate_optional_coupon_code(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Coupon code is required")
        if not normalized.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Coupon code can contain letters, numbers, hyphen, or underscore")
        return normalized


class ManualOrderCreate(BaseModel):
    user_name: str = Field(min_length=2, max_length=120)
    phone_number: str = Field(min_length=10, max_length=10)
    hostel: str = Field(min_length=2, max_length=120)
    delivery_type: Literal["hostel", "dayscholar"] = "hostel"
    amount: float = Field(gt=0)
    alternate_number: Optional[str] = Field(default=None, min_length=10, max_length=10)
    alternate_phone: Optional[str] = Field(default=None, min_length=10, max_length=10)

    @field_validator("user_name", "hostel")
    @classmethod
    def validate_text(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Field is required")
        return normalized

    @field_validator("phone_number", "alternate_phone")
    @classmethod
    def validate_phone(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            return None
        if not normalized.isdigit() or len(normalized) != 10:
            raise ValueError("Phone number must contain exactly 10 digits")
        return normalized




class PaymentSettingsUpdate(BaseModel):
    upi_id: Optional[str] = Field(default=None, max_length=120)
    footer_contact_number: Optional[str] = Field(default=None, max_length=20)

    @field_validator("upi_id")
    @classmethod
    def validate_upi_id(cls, value: Optional[str]):
        return value.strip() if value is not None else None

    @field_validator("footer_contact_number")
    @classmethod
    def validate_footer_contact_number(cls, value: Optional[str]):
        return value.strip() if value is not None else None


class PdfPricingSettingsUpdate(BaseModel):
    customer_single_rate: float = Field(ge=0)
    customer_double_rate: float = Field(ge=0)
    customer_additional_charge: float = Field(ge=0)
    vendor_single_rate: Optional[float] = Field(default=None, ge=0)
    vendor_double_rate: Optional[float] = Field(default=None, ge=0)
    vendor_additional_charge: Optional[float] = Field(default=None, ge=0)


class PaymentVerificationCreate(BaseModel):
    order_id: int
    utr_number: str = Field(min_length=4, max_length=120)
    transaction_id: Optional[str] = Field(default=None, max_length=120)

    @field_validator("utr_number")
    @classmethod
    def validate_payment_reference(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Payment reference is required")
        return normalized

    @field_validator("transaction_id")
    @classmethod
    def validate_optional_transaction_id(cls, value: Optional[str]):
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) < 4:
            raise ValueError("Transaction ID must be at least 4 characters")
        return normalized


PAYMENT_REJECTION_REASONS = (
    "Incorrect amount",
    "UTR not found",
    "Transaction not found",
    "Duplicate transaction",
    "Payment not received",
    "Suspicious payment",
    "Other",
)

FEEDBACK_CATEGORIES = {"Product Quality", "Pricing", "Payment", "Delivery", "Website Experience", "Customer Support", "Other"}


class FeedbackCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    category: Optional[str] = Field(default=None, max_length=40)
    comment: Optional[str] = Field(default=None, max_length=500)

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: Optional[str]):
        normalized = (value or "").strip()
        if normalized and normalized not in FEEDBACK_CATEGORIES:
            raise ValueError("Choose a valid feedback category")
        return normalized or None

    @field_validator("comment")
    @classmethod
    def validate_comment(cls, value: Optional[str]):
        normalized = (value or "").strip()
        if "<script" in normalized.lower():
            raise ValueError("Feedback contains unsupported content")
        return normalized or None


class FeedbackStatusUpdate(BaseModel):
    status: Literal["reviewed", "resolved"]


class PaymentRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str):
        normalized = value.strip()
        if normalized not in PAYMENT_REJECTION_REASONS:
            raise ValueError("Choose a rejection reason")
        return normalized

    @field_validator("notes")
    @classmethod
    def validate_notes(cls, value: Optional[str]):
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def require_note_for_other(self):
        if self.reason == "Other" and not self.notes:
            raise ValueError("Please add a note explaining the reason.")
        return self


class CartItemUpdate(BaseModel):
    quantity: Optional[int] = Field(default=None, gt=0)
    delivery_speed: Optional[str] = None

    @field_validator("delivery_speed")
    @classmethod
    def validate_delivery_speed(cls, value: Optional[str]):
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized not in {"standard", "faster", "fastest"}:
            raise ValueError("Choose standard, faster, or fastest delivery")
        return normalized


class DeliveryConfigurationUpdate(BaseModel):
    standard_estimated: str = Field(min_length=1, max_length=80)
    faster_price: float = Field(ge=0)
    faster_estimated: str = Field(min_length=1, max_length=80)
    faster_enabled: bool = True
    fastest_price: float = Field(ge=0)
    fastest_estimated: str = Field(min_length=1, max_length=80)
    fastest_enabled: bool = True


class PriorityFulfilmentUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=40)
    note: Optional[str] = Field(default=None, max_length=500)


class PrintQueueAction(BaseModel):
    item_name: str = Field(min_length=1, max_length=255)
    mode: Optional[str] = None
    print_type: str

    @field_validator("item_name")
    @classmethod
    def validate_item_name(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Item name is required")
        return normalized

    @field_validator("print_type")
    @classmethod
    def validate_queue_print_type(cls, value: str):
        normalized = value.strip().lower()
        if normalized not in {"single", "double", "single_side", "double_side"}:
            raise ValueError("Print type must be single or double")
        return value


class SupportMessageCreate(BaseModel):
    message: str = Field(min_length=3, max_length=1000)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Message is required")
        return normalized


class BannerUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    subtitle: Optional[str] = Field(default=None, max_length=400)
    link: Optional[str] = Field(default=None, max_length=500)
    clickable: Optional[bool] = None
    active: Optional[bool] = None


class ApiOrderItemCreate(BaseModel):
    book_id: int
    quantity: int = Field(gt=0)
    mode: Optional[str] = None
    print_type: Optional[str] = None


class ApiOrderCreate(BaseModel):
    username: str = Field(min_length=2, max_length=120)
    phone_number: str = Field(min_length=10, max_length=10)
    hostel: str = Field(min_length=2, max_length=120)
    alternate_phone: Optional[str] = Field(default=None, min_length=10, max_length=10)
    items: list[ApiOrderItemCreate]

    @field_validator("phone_number", "alternate_phone")
    @classmethod
    def validate_api_phone(cls, value: Optional[str]):
        if value is None:
            return value
        normalized = value.strip()
        if not normalized.isdigit() or len(normalized) != 10:
            raise ValueError("Phone number must contain exactly 10 digits")
        return normalized

    @field_validator("hostel", "username")
    @classmethod
    def validate_api_text(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Field is required")
        return normalized


class ApiOrderVerify(BaseModel):
    order_id: int
    utr_number: str = Field(min_length=4, max_length=120)
    transaction_id: str = Field(min_length=4, max_length=120)

    @field_validator("utr_number", "transaction_id")
    @classmethod
    def validate_code(cls, value: str):
        normalized = value.strip()
        if not normalized:
            raise ValueError("Field is required")
        return normalized


class BatchCreate(BaseModel):
    order_ids: list[int]


class SupportMessageCreate(BaseModel):
    message: str = Field(min_length=1)


class WalletPreviewRequest(BaseModel):
    wallet_amount: Optional[float] = Field(default=None, ge=0, le=1000000)
    coupon_code: Optional[str] = Field(default=None, max_length=40)

    @field_validator("coupon_code")
    @classmethod
    def normalize_preview_coupon(cls, value: Optional[str]):
        normalized = (value or "").strip().upper()
        return normalized or None


class WalletOrderConfirm(BaseModel):
    order_id: int


class ReferralValidateRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class ReferralConfigUpdate(BaseModel):
    enabled: bool
    reward_amount: float = Field(ge=0, le=100000)
    min_order_amount: float = Field(default=0, ge=0, le=1000000)
    max_reward_per_user: float = Field(default=0, ge=0, le=10000000)  # 0 = no limit
    eligible_status: Literal["approved", "delivered"] = "approved"
    wallet_enabled: bool = True
    wallet_only_orders: bool = False
    link_base_url: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=500)

    @field_validator("link_base_url")
    @classmethod
    def validate_link_base_url(cls, value: Optional[str]):
        normalized = (value or "").strip().rstrip("/")
        if not normalized:
            return None
        if not normalized.startswith(("http://", "https://")) or " " in normalized:
            raise ValueError("Referral link domain must start with http:// or https://")
        return normalized

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: Optional[str]):
        normalized = (value or "").strip()
        return normalized or None


class ReferralReviewRequest(BaseModel):
    action: Literal["credit", "reject", "reverse"]
    reason: str = Field(min_length=3, max_length=300)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str):
        normalized = value.strip()
        if len(normalized) < 3:
            raise ValueError("Please give a reason (at least 3 characters).")
        return normalized
