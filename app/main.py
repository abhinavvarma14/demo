import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import uuid
import logging
import base64
import random
import secrets
import time
import zipfile
from datetime import date as date_type, datetime, timezone, timedelta
from contextlib import asynccontextmanager
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlparse
from xml.sax.saxutils import escape
from html import escape as html_escape

import requests
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy import String, and_, cast, func, inspect, or_, text
from sqlalchemy.orm import Session, aliased, joinedload, selectinload
from PIL import Image
from PyPDF2 import PdfReader
import pypdfium2 as pdfium

try:
    from openpyxl import Workbook
except ImportError:  # Local dev can still run before requirements are installed.
    Workbook = None

from fastapi.concurrency import run_in_threadpool

load_dotenv()
load_dotenv(".env.local", override=True)
from . import models, schemas
from .database import SessionLocal, get_engine, init_engine

# Railway and most hosted log dashboards classify stderr as an error stream.
# Keep normal operational INFO records on stdout; exceptions continue to use
# logger.exception/logger.error and retain their error level and tracebacks.
logging.basicConfig(level=logging.INFO, stream=sys.stdout)
logger = logging.getLogger("batprint")
LOGIN_WINDOW_SECONDS = int(os.getenv("LOGIN_WINDOW_SECONDS", "300"))
LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
login_attempts: dict[str, list[float]] = {}
PDF_SINGLE_PRICE_PER_PAGE = 1.0
PDF_SINGLE_BASE_CHARGE = 60.0
PDF_DOUBLE_PRICE_PER_PAGE = 1.0
PDF_DOUBLE_BASE_CHARGE = 60.0
PDF_DOUBLE_PAGE_DIVISOR = 2.0
PAYMENT_UPI_SETTING_KEY = "payment_upi_id"
FOOTER_CONTACT_SETTING_KEY = "footer_contact_number"
DEFAULT_FOOTER_CONTACT_NUMBER = "9966030017"
DEFAULT_PAYMENT_UPI_ID = os.getenv("PAYMENT_UPI_ID", "").strip()
CF_API_VERSION = os.getenv("CASHFREE_API_VERSION", "2026-01-01").strip()
CF_ENVIRONMENT = os.getenv("CASHFREE_ENVIRONMENT", "production").strip().lower()
CF_CLIENT_ID = os.getenv("CASHFREE_CLIENT_ID", "").strip()
CF_CLIENT_SECRET = os.getenv("CASHFREE_CLIENT_SECRET", "").strip()
CF_FRONTEND_RETURN_URL = os.getenv("CASHFREE_RETURN_URL", "").strip()
CF_WEBHOOK_URL = os.getenv("CASHFREE_WEBHOOK_URL", "").strip()
UPI_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,255}@[A-Za-z][A-Za-z0-9._-]{1,63}$")
PDF_PRICING_SETTING_PREFIX = "pdf_pricing_"
DELIVERY_CONFIG_SETTING_KEY = "faster_delivery_configuration"
DELIVERY_SPEEDS = ("standard", "faster", "fastest")
DEFAULT_DELIVERY_CONFIG = {
    "standard": {"price": 0.0, "estimated": "Regular delivery", "enabled": True},
    "faster": {"price": 20.0, "estimated": "2 days", "enabled": True},
    "fastest": {"price": 40.0, "estimated": "24 hours", "enabled": True},
}
PDF_PRICING_DEFAULTS = {
    "customer_single_rate": PDF_SINGLE_PRICE_PER_PAGE,
    "customer_double_rate": PDF_DOUBLE_PRICE_PER_PAGE,
    "customer_additional_charge": PDF_SINGLE_BASE_CHARGE,
    "vendor_single_rate": None,
    "vendor_double_rate": None,
    "vendor_additional_charge": None,
}

BOOK_PREVIEW_RENDER_SCALE = 1.5
BOOK_PREVIEW_MAX_PAGES = 5
SCHEMA_REVISION = "2026-12-01-1"
SCHEMA_REVISION_SETTING_KEY = "schema_revision"
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "https://batprint.vercel.app").rstrip("/")

def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def cashfree_base_url() -> str:
    if CF_ENVIRONMENT == "sandbox":
        return "https://sandbox.cashfree.com/pg"
    if CF_ENVIRONMENT == "production":
        return "https://api.cashfree.com/pg"
    raise RuntimeError("CASHFREE_ENVIRONMENT must be 'sandbox' or 'production'.")


def require_cashfree_configuration() -> None:
    if not CF_CLIENT_ID or not CF_CLIENT_SECRET:
        raise HTTPException(status_code=503, detail="Online payments are temporarily unavailable.")


def cashfree_headers(idempotency_key: str | None = None) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "x-api-version": CF_API_VERSION,
        "x-client-id": CF_CLIENT_ID,
        "x-client-secret": CF_CLIENT_SECRET,
    }
    if idempotency_key:
        headers["x-idempotency-key"] = idempotency_key
    return headers


SECRET_KEY = get_required_env("SECRET_KEY")
ALGORITHM = get_required_env("ALGORITHM")
ACCESS_TOKEN_EXPIRE_MINUTES = int(get_required_env("ACCESS_TOKEN_EXPIRE_MINUTES"))
_railway_public_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
if _railway_public_domain:
    _railway_public_domain = (
        _railway_public_domain.removeprefix("https://")
        .removeprefix("http://")
        .rstrip("/")
    )
    _backend_origin = f"https://{_railway_public_domain}"
else:
    _backend_origin = "https://demo-production-902a.up.railway.app"

CF_FRONTEND_RETURN_URL = CF_FRONTEND_RETURN_URL or f"{PUBLIC_SITE_URL}/checkout"
CF_WEBHOOK_URL = CF_WEBHOOK_URL or f"{_backend_origin}/payment/cashfree/webhook"

DEFAULT_CORS_ORIGINS = [
    "https://demo-ashy-sigma.vercel.app",
    "https://batprint.vercel.app",
    "https://www.batprint.vercel.app",
    # Backend origin (so same-domain tools/clients won't trip CORS).
    # Uses the provider-provided domain when available; falls back to the current hardcoded Railway domain.
    _backend_origin,
    "http://localhost:5173",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
]

def build_cors_origins() -> list[str]:
    configured_origins: list[str] = []
    for env_name in ("FRONTEND_URL", "CORS_ORIGINS"):
        raw_value = os.getenv(env_name, "")
        if not raw_value:
            continue
        configured_origins.extend(
            origin.strip().rstrip("/")
            for origin in raw_value.split(",")
            if origin.strip()
        )

    merged_origins: list[str] = []
    for origin in [*DEFAULT_CORS_ORIGINS, *configured_origins]:
        normalized_origin = origin.strip().rstrip("/")
        if normalized_origin and normalized_origin not in merged_origins:
            merged_origins.append(normalized_origin)

    return merged_origins


CORS_ORIGINS = build_cors_origins()
CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Accept", "Content-Type", "Authorization", "Idempotency-Key", "x-api-key", "X-Requested-With"]
CORS_HEADER_VALUE = ", ".join(CORS_HEADERS)
CORS_METHOD_VALUE = ", ".join(CORS_METHODS)

UPLOAD_DIR = Path("app/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB engine at startup so Neon/Railway connection issues are logged clearly.
    app.state.ready = False
    engine = init_engine(logger=logger)

    def init_db():
        models.Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            # Full schema inspection/index work is expensive on a waking Neon
            # database. Run it only once per explicit revision instead of at
            # every Railway restart.
            if get_setting_value(db, SCHEMA_REVISION_SETTING_KEY) != SCHEMA_REVISION:
                sync_schema()
                set_setting_value(db, SCHEMA_REVISION_SETTING_KEY, SCHEMA_REVISION)
                db.commit()
            migrate_legacy_passwords(db)
            migrate_legacy_delivery_roles(db)
            seed_defaults()
            seed_payment_settings(db)
        finally:
            db.close()

    try:
        logger.info("Starting synchronous DB initializations...")
        # Do not cancel a synchronous migration thread mid-flight: that left
        # deployments accepting requests while migrations were still running.
        await run_in_threadpool(init_db)
        app.state.ready = True
        logger.info("DB initializations completed successfully.")
    except Exception:
        logger.exception("Startup DB initialization failed; application will not become ready.")
        raise

    try:
        yield
    finally:
        app.state.ready = False


app = FastAPI(title="Batman Printing Backend", lifespan=lifespan)
app.state.ready = False

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=CORS_METHODS,
    allow_headers=CORS_HEADERS,
    expose_headers=["Content-Disposition"],
    max_age=86400,
)

logger.info("configured cors origins=%s", CORS_ORIGINS)


def is_allowed_cors_origin(origin: str | None) -> bool:
    if not origin:
        return False

    normalized_origin = origin.strip().rstrip("/")
    if normalized_origin in CORS_ORIGINS:
        return True

    # Allow BatPrint Vercel preview deployments without using "*" with credentials.
    return normalized_origin.startswith("https://batprint-") and normalized_origin.endswith(".vercel.app")


def cors_response_headers(request: Request) -> dict[str, str]:
    origin = request.headers.get("origin")
    if not is_allowed_cors_origin(origin):
        return {}

    requested_headers = request.headers.get("access-control-request-headers")
    return {
        "Access-Control-Allow-Origin": origin.strip().rstrip("/"),
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Methods": CORS_METHOD_VALUE,
        "Access-Control-Allow-Headers": requested_headers or CORS_HEADER_VALUE,
        "Access-Control-Expose-Headers": "Content-Disposition",
        "Access-Control-Max-Age": "86400",
        "Vary": "Origin",
    }


@app.middleware("http")
async def ensure_cors_headers(request: Request, call_next):
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=cors_response_headers(request))

    response = await call_next(request)
    for key, value in cors_response_headers(request).items():
        response.headers[key] = value
    return response


@app.options("/{full_path:path}", include_in_schema=False)
def preflight_handler(full_path: str, request: Request):
    return Response(
        status_code=204,
        headers=cors_response_headers(request),
    )


app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    first_error = exc.errors()[0] if exc.errors() else None
    message = first_error.get("msg", "Invalid request") if first_error else "Invalid request"
    if message.startswith("Value error, "):
        message = message.replace("Value error, ", "", 1)
    return JSONResponse(status_code=422, content={"detail": message})

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def sanitize_username(value: str) -> str:
    return value.strip().lower()


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def is_password_hashed(password_value: str | None) -> bool:
    return bool(password_value) and pwd_context.identify(password_value) is not None


def verify_password(plain_password: str, stored_password_hash: str | None) -> bool:
    if not stored_password_hash:
        return False
    if is_password_hashed(stored_password_hash):
        return pwd_context.verify(plain_password, stored_password_hash)
    return plain_password == stored_password_hash


def migrate_legacy_passwords(db: Session):
    legacy_users = db.query(models.User).all()
    updated = 0
    for user in legacy_users:
        source_password = user.password_hash or user.password
        if source_password and not is_password_hashed(source_password):
            hashed_password = hash_password(source_password)
            user.password_hash = hashed_password
            user.password = hashed_password
            updated += 1
        elif user.password_hash and is_password_hashed(user.password_hash) and user.password != user.password_hash:
            user.password = user.password_hash
            updated += 1
    if updated:
        db.commit()
        logger.info("migrated legacy plaintext passwords count=%s", updated)


def get_login_key(request: Request, username: str) -> str:
    client_host = request.client.host if request.client else "unknown"
    return f"{client_host}:{sanitize_username(username).lower()}"


def is_rate_limited(login_key: str) -> bool:
    now = time.time()
    attempts = [attempt for attempt in login_attempts.get(login_key, []) if now - attempt < LOGIN_WINDOW_SECONDS]
    login_attempts[login_key] = attempts
    return len(attempts) >= LOGIN_MAX_ATTEMPTS


def record_failed_login(login_key: str):
    now = time.time()
    attempts = [attempt for attempt in login_attempts.get(login_key, []) if now - attempt < LOGIN_WINDOW_SECONDS]
    attempts.append(now)
    login_attempts[login_key] = attempts


def clear_failed_logins(login_key: str):
    login_attempts.pop(login_key, None)


def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
):
    credentials_exception = HTTPException(status_code=401, detail="Invalid authentication")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user = db.query(models.User).filter(models.User.id == int(user_id)).first()
    if user is None:
        raise credentials_exception

    return user


def require_admin(current_user: models.User):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")


def get_current_admin_user(
    current_user: models.User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


def get_current_delivery_user(
    current_user: models.User = Depends(get_current_user),
):
    if current_user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="Manager access required")
    return current_user


def get_current_manager_user(current_user: models.User = Depends(get_current_user)):
    if current_user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="Manager access required")
    return current_user


def get_current_accountant_user(current_user: models.User = Depends(get_current_user)):
    # The old manual-payment workspace is intentionally retired.  Admin payment
    # routes remain separate; operational users must never receive payment data.
    raise HTTPException(status_code=403, detail="This legacy payment endpoint is unavailable")


def normalize_mode(value: str | None):
    if not value:
        return None
    normalized = value.strip().lower().replace("&", "and").replace(" ", "_")
    mapping = {
        "black_and_white": "black_white",
        "blackwhite": "black_white",
        "bw": "black_white",
        "black_white": "black_white",
        "color": "color",
        "colour": "color",
    }
    return mapping.get(normalized, normalized)


def normalize_print_type(value: str | None):
    if not value:
        return ""
    normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "single_side": "single",
        "single": "single",
        "double_side": "double",
        "double": "double",
    }
    return mapping.get(normalized, normalized)


def validate_mode_or_raise(value: str | None):
    normalized = normalize_mode(value)
    if not normalized:
        raise HTTPException(status_code=400, detail="Mode is required")
    return normalized


def validate_print_type_or_raise(value: str | None):
    normalized = normalize_print_type(value)
    if normalized not in {"single", "double"}:
        raise HTTPException(status_code=400, detail="Print type must be single or double")
    return normalized


def get_pdf_pricing_settings(db: Session | None = None) -> dict:
    settings = dict(PDF_PRICING_DEFAULTS)
    if db is None:
        return settings

    rows = (
        db.query(models.AppSetting)
        .filter(models.AppSetting.key.in_([f"{PDF_PRICING_SETTING_PREFIX}{key}" for key in settings]))
        .all()
    )
    for row in rows:
        setting_name = row.key.removeprefix(PDF_PRICING_SETTING_PREFIX)
        if setting_name not in settings:
            continue
        if row.value in (None, ""):
            settings[setting_name] = None
            continue
        try:
            settings[setting_name] = float(row.value)
        except (TypeError, ValueError):
            logger.warning("invalid pdf pricing setting key=%s value=%s", row.key, row.value)
    return settings


def set_pdf_pricing_settings(db: Session, payload: schemas.PdfPricingSettingsUpdate) -> dict:
    values = payload.model_dump()
    for key, value in values.items():
        set_setting_value(db, f"{PDF_PRICING_SETTING_PREFIX}{key}", "" if value is None else str(float(value)))
    return get_pdf_pricing_settings(db)


def get_pdf_pricing_values(print_type: str | None, db: Session | None = None):
    normalized_print_type = normalize_print_type(print_type) or "single"
    settings = get_pdf_pricing_settings(db)
    if normalized_print_type == "double":
        return {
            "print_type": "double",
            "price_per_page": settings["customer_double_rate"],
            "base_charge": settings["customer_additional_charge"],
            "actual_price_per_page": settings["vendor_double_rate"],
            "actual_base_charge": settings["vendor_additional_charge"],
        }
    return {
        "print_type": "single",
        "price_per_page": settings["customer_single_rate"],
        "base_charge": settings["customer_additional_charge"],
        "actual_price_per_page": settings["vendor_single_rate"],
        "actual_base_charge": settings["vendor_additional_charge"],
    }


def calculate_pdf_total(total_pages: int, print_type: str | None = None, db: Session | None = None) -> float:
    pricing = get_pdf_pricing_values(print_type, db)
    if pricing["print_type"] == "double":
        # Custom double-sided printing is charged by the requested sheet formula.
        return round((total_pages / PDF_DOUBLE_PAGE_DIVISOR) * pricing["price_per_page"] + pricing["base_charge"], 2)
    return (total_pages * pricing["price_per_page"]) + pricing["base_charge"]


def calculate_pdf_units(total_pages: int, print_type: str | None = None) -> float:
    normalized_print_type = normalize_print_type(print_type) or "single"
    if normalized_print_type == "double":
        return total_pages / PDF_DOUBLE_PAGE_DIVISOR
    return total_pages


def calculate_pdf_vendor_total(total_pages: int, print_type: str | None = None, db: Session | None = None) -> float | None:
    if db is None:
        return None

    normalized_print_type = normalize_print_type(print_type) or "single"
    pricing = get_pdf_pricing_values(normalized_print_type, db)
    if pricing["actual_price_per_page"] is None:
        return None

    if normalized_print_type == "double":
        units = total_pages / PDF_DOUBLE_PAGE_DIVISOR
    else:
        units = total_pages
    return round((units * pricing["actual_price_per_page"]) + (pricing["actual_base_charge"] or 0), 2)


def calculate_book_vendor_prices(
    book: models.Book | None,
    print_type: str | None,
    quantity: int,
    db: Session,
) -> tuple[float | None, float | None]:
    if not book or not getattr(book, "page_count", None):
        return None, None

    vendor_unit_price = calculate_pdf_vendor_total(book.page_count, print_type, db)
    if vendor_unit_price is None:
        return None, None
    return vendor_unit_price, round(vendor_unit_price * quantity, 2)


def get_suggested_book_prices(total_pages: int | None, db: Session) -> list[dict]:
    if not total_pages or total_pages <= 0:
        return []
    return [
        {
            "mode": "",
            "print_type": "single",
            "price": calculate_pdf_total(total_pages, "single", db),
            "vendor_cost": calculate_pdf_vendor_total(total_pages, "single", db),
        },
        {
            "mode": "",
            "print_type": "double",
            "price": calculate_pdf_total(total_pages, "double", db),
            "vendor_cost": calculate_pdf_vendor_total(total_pages, "double", db),
        },
]


def sync_book_price_suggestions(book: models.Book, db: Session, overwrite_existing: bool = False) -> int:
    suggestions = get_suggested_book_prices(book.page_count, db)
    if not suggestions:
        return 0

    changed = 0
    for suggestion in suggestions:
        matching_options = [
            option
            for option in book.options
            if normalize_print_type(option.print_type) == suggestion["print_type"]
        ]
        if matching_options:
            if overwrite_existing:
                for option in matching_options:
                    if option.price != suggestion["price"]:
                        option.price = suggestion["price"]
                        changed += 1
            continue
        db.add(
            models.BookOption(
                book_id=book.id,
                mode=suggestion["mode"],
                print_type=suggestion["print_type"],
                price=suggestion["price"],
                max_copies=15,
            )
        )
        changed += 1
    return changed


def ensure_book_price_suggestions(book: models.Book, db: Session):
    sync_book_price_suggestions(book, db, overwrite_existing=False)


def update_all_book_price_suggestions(db: Session) -> dict:
    books = (
        db.query(models.Book)
        .options(joinedload(models.Book.options))
        .filter(models.Book.page_count.isnot(None), models.Book.page_count > 0)
        .all()
    )
    changed_options = 0
    changed_books = 0
    for book in books:
        changed = sync_book_price_suggestions(book, db, overwrite_existing=True)
        if changed:
            changed_options += changed
            changed_books += 1
    return {"updated_books": changed_books, "updated_options": changed_options}


def calculate_profit(customer_total: float | None, vendor_total: float | None) -> float | None:
    if customer_total is None or vendor_total is None:
        return None
    return round(float(customer_total) - float(vendor_total), 2)


def calculate_order_profit(final_customer_total: float, vendor_total: float | None) -> float | None:
    return calculate_profit(final_customer_total, vendor_total)


def allocated_customer_item_total(item_total: float, subtotal: float, final_total: float) -> float:
    if subtotal <= 0:
        return round(item_total, 2)
    return round(float(item_total) * (float(final_total) / float(subtotal)), 2)


def sum_nullable(values) -> float | None:
    total = 0.0
    for value in values:
        if value is None:
            return None
        total += float(value or 0)
    return round(total, 2)


VALID_ORDER_STATUSES = {
    "pending_verification",
    "approved",
    "rejected",
    "batched",
    "printing",
    "printing_completed",
    "binding_packaging",
    "ready_for_delivery",
    "out_for_delivery",
    "delivered",
}

LEGACY_ORDER_STATUS_ALIASES = {
    "paid": "approved",
    "ready": "printing",
}


def get_pending_print_queue_query(db: Session):
    return (
        db.query(models.OrderItem)
        .join(models.Order, models.Order.id == models.OrderItem.order_id)
        .filter(
            models.OrderItem.printed.is_(False),
            models.Order.status.in_(["approved", "printing"]),
        )
    )


def apply_print_queue_filters(query, item_name: str, mode: str | None, print_type: str):
    normalized_mode = normalize_mode(mode) if mode else None
    normalized_print_type = normalize_print_type(print_type)
    query = query.filter(models.OrderItem.item_name == item_name)
    if normalized_mode is None:
        query = query.filter(models.OrderItem.mode.is_(None))
    else:
        query = query.filter(models.OrderItem.mode == normalized_mode)
    return query.filter(models.OrderItem.print_type == normalized_print_type)


def encode_print_group_id(item_name: str, mode: str | None, print_type: str) -> str:
    raw = f"{item_name}|{mode or ''}|{normalize_print_type(print_type) or ''}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("utf-8").rstrip("=")


def decode_print_group_id(group_id: str) -> tuple[str, str | None, str]:
    try:
        padded = group_id + "=" * (-len(group_id) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8")
        item_name, mode, print_type = decoded.split("|", 2)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid print group")

    if not item_name:
        raise HTTPException(status_code=400, detail="Invalid print group")

    return item_name, (mode or None), print_type


def sync_schema():
    engine = get_engine()
    inspector = inspect(engine)
    expected_columns = {
        "users": {
            "phone_number": "ALTER TABLE users ADD COLUMN phone_number VARCHAR",
            "hostel": "ALTER TABLE users ADD COLUMN hostel VARCHAR",
            "alternate_phone": "ALTER TABLE users ADD COLUMN alternate_phone VARCHAR",
            "created_at": "ALTER TABLE users ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            "password_hash": "ALTER TABLE users ADD COLUMN password_hash VARCHAR",
            "referral_code": "ALTER TABLE users ADD COLUMN referral_code VARCHAR",
        },
        "books": {
            "requires_details": "ALTER TABLE books ADD COLUMN requires_details BOOLEAN DEFAULT FALSE",
            "is_pinned": "ALTER TABLE books ADD COLUMN is_pinned BOOLEAN DEFAULT FALSE",
            "pdf_url": "ALTER TABLE books ADD COLUMN pdf_url VARCHAR",
            "pdf_public_id": "ALTER TABLE books ADD COLUMN pdf_public_id VARCHAR",
            "page_count": "ALTER TABLE books ADD COLUMN page_count INTEGER",
        },
        "uploads": {
            "stored_filename": "ALTER TABLE uploads ADD COLUMN stored_filename VARCHAR",
            "original_filename": "ALTER TABLE uploads ADD COLUMN original_filename VARCHAR",
            "mode": "ALTER TABLE uploads ADD COLUMN mode VARCHAR",
            "vendor_total_cost": "ALTER TABLE uploads ADD COLUMN vendor_total_cost FLOAT",
            "profit": "ALTER TABLE uploads ADD COLUMN profit FLOAT",
            "created_at": "ALTER TABLE uploads ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        },
        "book_options": {
            "actual_price": "ALTER TABLE book_options ADD COLUMN actual_price FLOAT",
        },
        "print_pricing": {
            "actual_price_per_page": "ALTER TABLE print_pricing ADD COLUMN actual_price_per_page FLOAT",
            "base_charge": "ALTER TABLE print_pricing ADD COLUMN base_charge FLOAT DEFAULT 0",
            "actual_base_charge": "ALTER TABLE print_pricing ADD COLUMN actual_base_charge FLOAT",
        },
        "cart_items": {
            "book_id": "ALTER TABLE cart_items ADD COLUMN book_id INTEGER",
            "upload_id": "ALTER TABLE cart_items ADD COLUMN upload_id INTEGER",
            "mode": "ALTER TABLE cart_items ADD COLUMN mode VARCHAR",
            "print_type": "ALTER TABLE cart_items ADD COLUMN print_type VARCHAR",
            "item_name": "ALTER TABLE cart_items ADD COLUMN item_name VARCHAR",
            "unit_price": "ALTER TABLE cart_items ADD COLUMN unit_price FLOAT DEFAULT 0",
            "total_price": "ALTER TABLE cart_items ADD COLUMN total_price FLOAT DEFAULT 0",
            "vendor_unit_price": "ALTER TABLE cart_items ADD COLUMN vendor_unit_price FLOAT",
            "vendor_total_cost": "ALTER TABLE cart_items ADD COLUMN vendor_total_cost FLOAT",
            "profit": "ALTER TABLE cart_items ADD COLUMN profit FLOAT",
            "leave_date": "ALTER TABLE cart_items ADD COLUMN leave_date VARCHAR",
            "leave_to_date": "ALTER TABLE cart_items ADD COLUMN leave_to_date VARCHAR",
            "request_reason": "ALTER TABLE cart_items ADD COLUMN request_reason VARCHAR",
            "delivery_speed": "ALTER TABLE cart_items ADD COLUMN delivery_speed VARCHAR DEFAULT 'standard'",
            "delivery_price_per_book": "ALTER TABLE cart_items ADD COLUMN delivery_price_per_book FLOAT DEFAULT 0",
            "delivery_estimated": "ALTER TABLE cart_items ADD COLUMN delivery_estimated VARCHAR",
            "delivery_total_charge": "ALTER TABLE cart_items ADD COLUMN delivery_total_charge FLOAT DEFAULT 0",
        },
        "order_items": {
            "book_id": "ALTER TABLE order_items ADD COLUMN book_id INTEGER",
            "upload_id": "ALTER TABLE order_items ADD COLUMN upload_id INTEGER",
            "item_name": "ALTER TABLE order_items ADD COLUMN item_name VARCHAR",
            "stored_filename": "ALTER TABLE order_items ADD COLUMN stored_filename VARCHAR",
            "original_filename": "ALTER TABLE order_items ADD COLUMN original_filename VARCHAR",
            "total_pages": "ALTER TABLE order_items ADD COLUMN total_pages INTEGER",
            "mode": "ALTER TABLE order_items ADD COLUMN mode VARCHAR",
            "print_type": "ALTER TABLE order_items ADD COLUMN print_type VARCHAR",
            "unit_price": "ALTER TABLE order_items ADD COLUMN unit_price FLOAT DEFAULT 0",
            "total_price": "ALTER TABLE order_items ADD COLUMN total_price FLOAT DEFAULT 0",
            "customer_unit_price": "ALTER TABLE order_items ADD COLUMN customer_unit_price FLOAT DEFAULT 0",
            "customer_total_price": "ALTER TABLE order_items ADD COLUMN customer_total_price FLOAT DEFAULT 0",
            "vendor_unit_price": "ALTER TABLE order_items ADD COLUMN vendor_unit_price FLOAT",
            "vendor_total_cost": "ALTER TABLE order_items ADD COLUMN vendor_total_cost FLOAT",
            "profit": "ALTER TABLE order_items ADD COLUMN profit FLOAT",
            "printed": "ALTER TABLE order_items ADD COLUMN printed BOOLEAN DEFAULT FALSE",
            "leave_date": "ALTER TABLE order_items ADD COLUMN leave_date VARCHAR",
            "leave_to_date": "ALTER TABLE order_items ADD COLUMN leave_to_date VARCHAR",
            "request_reason": "ALTER TABLE order_items ADD COLUMN request_reason VARCHAR",
            "delivery_speed": "ALTER TABLE order_items ADD COLUMN delivery_speed VARCHAR DEFAULT 'standard'",
            "delivery_price_per_book": "ALTER TABLE order_items ADD COLUMN delivery_price_per_book FLOAT DEFAULT 0",
            "delivery_estimated": "ALTER TABLE order_items ADD COLUMN delivery_estimated VARCHAR",
            "delivery_total_charge": "ALTER TABLE order_items ADD COLUMN delivery_total_charge FLOAT DEFAULT 0",
        },
        "orders": {
            "user_name": "ALTER TABLE orders ADD COLUMN user_name VARCHAR",
            "phone_number": "ALTER TABLE orders ADD COLUMN phone_number VARCHAR",
            "college_id": "ALTER TABLE orders ADD COLUMN college_id VARCHAR",
            "hostel": "ALTER TABLE orders ADD COLUMN hostel VARCHAR",
            "block": "ALTER TABLE orders ADD COLUMN block VARCHAR",
            "room_number": "ALTER TABLE orders ADD COLUMN room_number VARCHAR",
            "delivery_address": "ALTER TABLE orders ADD COLUMN delivery_address VARCHAR",
            "amount": "ALTER TABLE orders ADD COLUMN amount FLOAT DEFAULT 0",
            "payment_status": "ALTER TABLE orders ADD COLUMN payment_status VARCHAR DEFAULT 'pending'",
            "payment_method": "ALTER TABLE orders ADD COLUMN payment_method VARCHAR DEFAULT 'UPI'",
            "utr": "ALTER TABLE orders ADD COLUMN utr VARCHAR",
            "utr_number": "ALTER TABLE orders ADD COLUMN utr_number VARCHAR",
            "transaction_id": "ALTER TABLE orders ADD COLUMN transaction_id VARCHAR",
            "idempotency_key": "ALTER TABLE orders ADD COLUMN idempotency_key VARCHAR",
            "payment_verification_key": "ALTER TABLE orders ADD COLUMN payment_verification_key VARCHAR",
            "fraud_flag": "ALTER TABLE orders ADD COLUMN fraud_flag BOOLEAN DEFAULT FALSE",
            "verification_notes": "ALTER TABLE orders ADD COLUMN verification_notes VARCHAR",
            "unique_amount": "ALTER TABLE orders ADD COLUMN unique_amount FLOAT",
            "subtotal_amount": "ALTER TABLE orders ADD COLUMN subtotal_amount FLOAT DEFAULT 0",
            "coupon_code": "ALTER TABLE orders ADD COLUMN coupon_code VARCHAR",
            "coupon_discount": "ALTER TABLE orders ADD COLUMN coupon_discount FLOAT DEFAULT 0",
            "vendor_total_cost": "ALTER TABLE orders ADD COLUMN vendor_total_cost FLOAT",
            "profit": "ALTER TABLE orders ADD COLUMN profit FLOAT",
            "batch_ref_id": "ALTER TABLE orders ADD COLUMN batch_ref_id INTEGER",
            "payment_submitted_at": "ALTER TABLE orders ADD COLUMN payment_submitted_at TIMESTAMP",
            "verified_at": "ALTER TABLE orders ADD COLUMN verified_at TIMESTAMP",
            "verified_by": "ALTER TABLE orders ADD COLUMN verified_by VARCHAR",
            "rejected_at": "ALTER TABLE orders ADD COLUMN rejected_at TIMESTAMP",
            "rejected_by": "ALTER TABLE orders ADD COLUMN rejected_by VARCHAR",
            "rejection_reason": "ALTER TABLE orders ADD COLUMN rejection_reason VARCHAR",
            "admin_notes": "ALTER TABLE orders ADD COLUMN admin_notes VARCHAR",
            "wallet_amount_paise": "ALTER TABLE orders ADD COLUMN wallet_amount_paise INTEGER DEFAULT 0",
            "printing_started_at": "ALTER TABLE orders ADD COLUMN printing_started_at TIMESTAMP",
            "delivery_ready_at": "ALTER TABLE orders ADD COLUMN delivery_ready_at TIMESTAMP",
            "delivered_at": "ALTER TABLE orders ADD COLUMN delivered_at TIMESTAMP",
            "payment_started_at": "ALTER TABLE orders ADD COLUMN payment_started_at TIMESTAMP",
            "expires_at": "ALTER TABLE orders ADD COLUMN expires_at TIMESTAMP",
            "delivery_upgrade_total": "ALTER TABLE orders ADD COLUMN delivery_upgrade_total FLOAT DEFAULT 0",
            "priority_fulfilment_status": "ALTER TABLE orders ADD COLUMN priority_fulfilment_status VARCHAR",
        },
        "support_threads": {
            "status": "ALTER TABLE support_threads ADD COLUMN status VARCHAR DEFAULT 'open'",
            "created_at": "ALTER TABLE support_threads ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            "updated_at": "ALTER TABLE support_threads ADD COLUMN updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        },
        "support_messages": {
            "user_id": "ALTER TABLE support_messages ADD COLUMN user_id INTEGER",
            "sender_role": "ALTER TABLE support_messages ADD COLUMN sender_role VARCHAR DEFAULT 'user'",
            "created_at": "ALTER TABLE support_messages ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        },
        "print_batches": {
            "total_vendor_cost": "ALTER TABLE print_batches ADD COLUMN total_vendor_cost FLOAT",
            "total_profit": "ALTER TABLE print_batches ADD COLUMN total_profit FLOAT",
        },
    }

    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("SET lock_timeout = '5s'"))
        
        for table_name, ddl_map in expected_columns.items():
            if table_name not in inspector.get_table_names():
                continue
            existing = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, ddl in ddl_map.items():
                if column_name not in existing:
                    connection.execute(text(ddl))

        user_columns = {column["name"] for column in inspector.get_columns("users")} if "users" in inspector.get_table_names() else set()
        if "password_hash" in user_columns and "password" in user_columns:
            connection.execute(
                text(
                    "UPDATE users SET password_hash = password "
                    "WHERE (password_hash IS NULL OR password_hash = '') AND password IS NOT NULL"
                )
            )
            connection.execute(
                text(
                    "UPDATE users SET password = password_hash "
                    "WHERE password_hash IS NOT NULL AND (password IS NULL OR password = '')"
                )
            )

        for statement in [
            "CREATE INDEX IF NOT EXISTS ix_order_items_order_id ON order_items (order_id)",
            "CREATE INDEX IF NOT EXISTS ix_order_items_book_id ON order_items (book_id)",
            "CREATE INDEX IF NOT EXISTS ix_order_items_printed ON order_items (printed)",
            "CREATE INDEX IF NOT EXISTS ix_book_options_book_id ON book_options (book_id)",
            "CREATE INDEX IF NOT EXISTS ix_support_threads_user_id ON support_threads (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_support_messages_thread_id ON support_messages (thread_id)",
            "CREATE INDEX IF NOT EXISTS ix_orders_utr ON orders (utr)",
            "CREATE INDEX IF NOT EXISTS ix_orders_transaction_id ON orders (transaction_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_orders_idempotency_key_unique ON orders (idempotency_key) WHERE idempotency_key IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_orders_payment_verification_key_unique ON orders (payment_verification_key) WHERE payment_verification_key IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_coupons_code ON coupons (code)",
            "CREATE INDEX IF NOT EXISTS ix_coupons_status ON coupons (status)",
            "CREATE INDEX IF NOT EXISTS ix_coupon_redemptions_coupon_id ON coupon_redemptions (coupon_id)",
            "CREATE INDEX IF NOT EXISTS ix_coupon_redemptions_user_id ON coupon_redemptions (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_coupon_redemptions_order_id ON coupon_redemptions (order_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_coupon_redemptions_coupon_user_unique ON coupon_redemptions (coupon_id, user_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code_unique ON users (referral_code) WHERE referral_code IS NOT NULL",
        ]:
            connection.execute(text(statement))

    ensure_payment_reference_indexes(engine)


# Case-insensitive uniqueness of a submitted UTR / transaction ID, enforced by the database so two simultaneous
# submissions can never both succeed. Empty transaction IDs (it is optional) are excluded from the index.
PAYMENT_REFERENCE_INDEXES = (
    ("ix_orders_utr_number_unique", "lower(utr_number)", "utr_number IS NOT NULL AND utr_number <> ''"),
    ("ix_orders_transaction_id_unique", "lower(transaction_id)", "transaction_id IS NOT NULL AND transaction_id <> ''"),
)


def ensure_payment_reference_indexes(engine):
    """Create the unique payment-reference indexes without ever risking startup.

    Existing databases may already hold duplicates from before this protection existed. A unique index cannot be
    built over them, so in that case the index is skipped with a warning (the application-level check still
    applies) and nothing is deleted or modified. Each index runs in its own transaction so a failure cannot abort
    the rest of the schema sync.
    """
    for index_name, expression, predicate in PAYMENT_REFERENCE_INDEXES:
        try:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text("SET lock_timeout = '5s'"))
                duplicate_groups = connection.execute(
                    text(
                        f"SELECT COUNT(*) FROM (SELECT {expression} FROM orders WHERE {predicate} "
                        f"GROUP BY {expression} HAVING COUNT(*) > 1) AS duplicates"
                    )
                ).scalar() or 0
                if duplicate_groups:
                    logger.warning(
                        "skipped unique index %s: %s existing duplicate group(s) must be resolved first",
                        index_name,
                        duplicate_groups,
                    )
                    continue
                connection.execute(
                    text(f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} ON orders ({expression}) WHERE {predicate}")
                )
        except Exception:
            logger.exception("could not ensure unique index %s", index_name)


def seed_defaults():
    db = SessionLocal()
    try:
        if db.query(models.PrintPricing).count() == 0:
            db.add_all(
                [
                    models.PrintPricing(mode="black_white", print_type="single", price_per_page=2.0),
                    models.PrintPricing(mode="black_white", print_type="double", price_per_page=1.5),
                    models.PrintPricing(mode="color", print_type="single", price_per_page=5.0),
                    models.PrintPricing(mode="color", print_type="double", price_per_page=4.0),
                ]
            )

        if db.query(models.Book).count() == 0:
            samples = [
                ("Engineering Math", "Y24", 120.0),
                ("Physics", "Y24", 100.0),
                ("Chemistry", "Y25", 140.0),
                ("Mechanics", "Y25", 110.0),
            ]
            for name, year, base_price in samples:
                book = models.Book(name=name, year=year, is_active=True)
                db.add(book)
                db.flush()
                db.add_all(
                    [
                        models.BookOption(book_id=book.id, mode="black_white", print_type="single", price=base_price),
                        models.BookOption(book_id=book.id, mode="black_white", print_type="double", price=base_price - 10),
                        models.BookOption(book_id=book.id, mode="color", print_type="single", price=base_price + 60),
                        models.BookOption(book_id=book.id, mode="color", print_type="double", price=base_price + 40),
                    ]
                )
        db.commit()
    finally:
        db.close()


def migrate_legacy_delivery_roles(db: Session):
    """Move legacy operational accounts to the manager role without changing accounts.

    Historical orders and login credentials remain untouched.  The old role names
    are deliberately no longer authorized by operational endpoints.
    """
    changed = db.query(models.User).filter(models.User.role.in_(("delivery", "accountant"))).update(
        {"role": "manager"}, synchronize_session=False
    )
    if changed:
        db.commit()
        logger.info("migrated %s legacy operational account(s) to manager", changed)


def get_pdf_pricing_rule(db: Session, mode: str, print_type: str):
    rule = (
        db.query(models.PrintPricing)
        .filter(
            models.PrintPricing.mode == normalize_mode(mode),
            models.PrintPricing.print_type == normalize_print_type(print_type),
            models.PrintPricing.is_active.is_(True),
        )
        .first()
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Pricing rule not found")
    return rule


def get_book_option(db: Session, book_id: int, mode: str, print_type: str):
    normalized_mode = (mode or "").strip()
    normalized_print_type = normalize_print_type(print_type)
    query = db.query(models.BookOption).filter(models.BookOption.book_id == book_id)
    if normalized_print_type:
        query = query.filter(models.BookOption.print_type == normalized_print_type)
    else:
        query = query.filter(or_(models.BookOption.print_type.is_(None), models.BookOption.print_type == ""))
    if normalized_mode:
        query = query.filter(models.BookOption.mode == normalized_mode)
    else:
        query = query.filter(or_(models.BookOption.mode.is_(None), models.BookOption.mode == ""))

    option = query.first()
    if not option:
        raise HTTPException(status_code=404, detail="Book pricing option not found")
    return option


def normalize_book_mode(value: str | None):
    if value is None:
        return ""
    return value.strip()


def get_cloudinary_config():
    cloudinary_url = os.getenv("CLOUDINARY_URL", "").strip()
    if not cloudinary_url:
        logger.error("PDF upload storage is unavailable: CLOUDINARY_URL is not configured")
        raise HTTPException(status_code=503, detail="PDF upload service is not configured. Please contact support.")

    parsed = urlparse(cloudinary_url)
    if parsed.scheme != "cloudinary" or not parsed.username or not parsed.password or not parsed.hostname:
        logger.error("PDF upload storage is unavailable: CLOUDINARY_URL is invalid")
        raise HTTPException(status_code=503, detail="PDF upload service is not configured. Please contact support.")

    return {
        "cloud_name": parsed.hostname,
        "api_key": parsed.username,
        "api_secret": parsed.password,
    }


def count_pdf_pages_or_raise(pdf_bytes: bytes) -> int:
    if not pdf_bytes.lstrip().startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Please upload a PDF file.")
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        page_count = len(reader.pages)
    except Exception:
        raise HTTPException(status_code=400, detail="Unable to read this PDF. Please upload a valid PDF.")

    if page_count <= 0:
        raise HTTPException(status_code=400, detail="Unable to read this PDF. Please upload a valid PDF.")
    return page_count


def cloudinary_signature(params: dict[str, str | int], api_secret: str) -> str:
    payload = "&".join(
        f"{key}={value}"
        for key, value in sorted(params.items())
        if value not in (None, "")
    )
    return hashlib.sha1(f"{payload}{api_secret}".encode("utf-8")).hexdigest()


def upload_book_pdf_to_cloudinary(book_id: int, pdf_bytes: bytes):
    config = get_cloudinary_config()
    timestamp = int(time.time())
    public_id = f"book-{book_id}-{uuid.uuid4().hex}"
    params = {
        "folder": "batprint/books",
        "public_id": public_id,
        "timestamp": timestamp,
    }
    signature = cloudinary_signature(params, config["api_secret"])
    upload_url = f"https://api.cloudinary.com/v1_1/{config['cloud_name']}/raw/upload"

    try:
        response = requests.post(
            upload_url,
            data={
                **params,
                "api_key": config["api_key"],
                "signature": signature,
            },
            files={"file": ("book.pdf", pdf_bytes, "application/pdf")},
            timeout=30,
        )
        response.raise_for_status()
    except requests.RequestException:
        logger.exception("book pdf cloudinary upload failed book_id=%s", book_id)
        raise HTTPException(status_code=502, detail="PDF upload failed. Please try again.")

    payload = response.json()
    secure_url = payload.get("secure_url") or payload.get("url")
    uploaded_public_id = payload.get("public_id")
    if not secure_url or not uploaded_public_id:
        logger.error("book pdf cloudinary response missing fields book_id=%s payload_keys=%s", book_id, sorted(payload.keys()))
        raise HTTPException(status_code=502, detail="PDF upload failed. Please try again.")
    return {"pdf_url": secure_url, "pdf_public_id": uploaded_public_id}


def upload_book_preview_image_to_cloudinary(book_id: int, page_number: int, image_bytes: bytes) -> dict:
    """Persist an optimized preview image without exposing the source PDF."""
    config = get_cloudinary_config()
    timestamp = int(time.time())
    params = {
        "folder": "batprint/book-previews",
        "public_id": f"book-{book_id}-page-{page_number}-{uuid.uuid4().hex}",
        "timestamp": timestamp,
    }
    signature = cloudinary_signature(params, config["api_secret"])
    upload_url = f"https://api.cloudinary.com/v1_1/{config['cloud_name']}/image/upload"

    try:
        response = requests.post(
            upload_url,
            data={**params, "api_key": config["api_key"], "signature": signature},
            files={"file": (f"book-{book_id}-page-{page_number}.webp", image_bytes, "image/webp")},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException:
        logger.exception("book preview upload failed book_id=%s page=%s", book_id, page_number)
        raise HTTPException(status_code=502, detail="Preview generation failed. Please try again.")

    preview_url = payload.get("secure_url") or payload.get("url")
    if not preview_url:
        logger.error("book preview upload missing URL book_id=%s page=%s", book_id, page_number)
        raise HTTPException(status_code=502, detail="Preview generation failed. Please try again.")
    return {"preview_url": preview_url, "preview_public_id": payload.get("public_id")}


def upload_image_to_cloudinary(image_bytes: bytes, filename: str, folder: str) -> str:
    """Store an admin-managed image durably without exposing Cloudinary credentials."""
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Please choose an image.")
    if len(image_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image must be smaller than 10 MB.")

    suffix = Path(filename or "image").suffix.lower()
    if suffix not in {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}:
        raise HTTPException(status_code=400, detail="Please upload a PNG, JPG, WEBP, GIF, or AVIF image.")

    config = get_cloudinary_config()
    timestamp = int(time.time())
    params = {
        "folder": folder,
        "public_id": f"{Path(filename or 'image').stem[:60]}-{uuid.uuid4().hex}",
        "timestamp": timestamp,
    }
    signature = cloudinary_signature(params, config["api_secret"])
    try:
        response = requests.post(
            f"https://api.cloudinary.com/v1_1/{config['cloud_name']}/image/upload",
            data={**params, "api_key": config["api_key"], "signature": signature},
            files={"file": (filename or "image", image_bytes)},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException:
        logger.exception("cloudinary image upload failed folder=%s", folder)
        raise HTTPException(status_code=502, detail="Image upload failed. Please try again.")

    secure_url = payload.get("secure_url") or payload.get("url")
    if not secure_url or not str(secure_url).startswith("https://"):
        logger.error("cloudinary image upload response missing secure URL folder=%s", folder)
        raise HTTPException(status_code=502, detail="Image upload failed. Please try again.")
    return secure_url


def generate_book_preview_pages(book_id: int, pdf_bytes: bytes, total_pages: int) -> list[dict]:
    """Render only the customer-visible pages while an admin upload is in progress."""
    document = None
    generated_pages: list[dict] = []
    try:
        document = pdfium.PdfDocument(pdf_bytes)
        preview_count = min(total_pages, len(document), BOOK_PREVIEW_MAX_PAGES)
        for page_number in range(1, preview_count + 1):
            page = bitmap = None
            try:
                page = document[page_number - 1]
                bitmap = page.render(scale=BOOK_PREVIEW_RENDER_SCALE)
                image = bitmap.to_pil()
                image.thumbnail((1400, 2200), Image.Resampling.LANCZOS)
                output = BytesIO()
                image.save(output, format="WEBP", quality=78, method=4)
                generated_pages.append(
                    {"page_number": page_number, **upload_book_preview_image_to_cloudinary(book_id, page_number, output.getvalue())}
                )
            finally:
                for resource in (bitmap, page):
                    close = getattr(resource, "close", None)
                    if callable(close):
                        close()
        return generated_pages
    except HTTPException:
        raise
    except Exception:
        logger.exception("book preview generation failed book_id=%s", book_id)
        raise HTTPException(status_code=502, detail="Preview generation failed. Please try again.")
    finally:
        close = getattr(document, "close", None)
        if callable(close):
            close()


def replace_book_preview_pages(db: Session, book_id: int, preview_pages: list[dict]) -> None:
    db.query(models.BookPreviewPage).filter(models.BookPreviewPage.book_id == book_id).delete(synchronize_session=False)
    for preview_page in preview_pages:
        db.add(
            models.BookPreviewPage(
                book_id=book_id,
                page_number=preview_page["page_number"],
                preview_url=preview_page["preview_url"],
                preview_public_id=preview_page.get("preview_public_id"),
            )
        )


def ensure_persistent_book_preview_pages(book: models.Book, db: Session) -> list[models.BookPreviewPage]:
    """Generate missing persistent previews for the admin-only backfill operation."""
    expected_count = min(book.page_count or 0, BOOK_PREVIEW_MAX_PAGES)
    existing_pages = (
        db.query(models.BookPreviewPage)
        .filter(models.BookPreviewPage.book_id == book.id)
        .order_by(models.BookPreviewPage.page_number)
        .all()
    )
    if expected_count and [page.page_number for page in existing_pages] == list(range(1, expected_count + 1)):
        return existing_pages

    generated_pages = generate_book_preview_pages(
        book.id,
        get_cached_book_pdf_bytes(book.pdf_public_id),
        book.page_count or 0,
    )
    replace_book_preview_pages(db, book.id, generated_pages)
    db.commit()
    return (
        db.query(models.BookPreviewPage)
        .filter(models.BookPreviewPage.book_id == book.id)
        .order_by(models.BookPreviewPage.page_number)
        .all()
    )


def build_cloudinary_pdf_download_url(public_id: str):
    """Build a short-lived Cloudinary download URL used only by the backend."""
    config = get_cloudinary_config()
    timestamp = int(time.time())
    params = {
        "public_id": public_id,
        "format": "pdf",
        "type": "upload",
        "attachment": "false",
        "timestamp": timestamp,
        "expires_at": timestamp + 5 * 60,
    }
    signature = cloudinary_signature(params, config["api_secret"])
    query = urlencode({**params, "signature": signature, "api_key": config["api_key"]})
    return f"https://api.cloudinary.com/v1_1/{config['cloud_name']}/raw/download?{query}"


def fetch_book_pdf_bytes_from_cloudinary(public_id: str) -> bytes:
    response = None
    try:
        response = requests.get(
            build_cloudinary_pdf_download_url(public_id),
            timeout=(10, 60),
        )
        response.raise_for_status()
    except requests.RequestException:
        logger.exception("book pdf cloudinary download failed public_id=%s", public_id)
        raise HTTPException(status_code=502, detail="Preview unavailable")
    try:
        content_type = response.headers.get("Content-Type", "").lower()
        pdf_bytes = response.content
        if not content_type.startswith("application/pdf") or not pdf_bytes.startswith(b"%PDF"):
            logger.error("book pdf cloudinary download returned invalid pdf content_type=%s", content_type or "missing")
            raise HTTPException(status_code=502, detail="Preview unavailable")
        return pdf_bytes
    finally:
        if response is not None:
            response.close()


@lru_cache(maxsize=4)
def get_cached_book_pdf_bytes(public_id: str) -> bytes:
    """Keep a small server-side cache so lazy pages do not re-download a PDF."""
    return fetch_book_pdf_bytes_from_cloudinary(public_id)


def cloudinary_public_id_from_pdf_url(pdf_url: str | None) -> str | None:
    """Recover the raw-upload public ID for legacy Cloudinary book records."""
    if not pdf_url:
        return None
    parsed = urlparse(pdf_url)
    if parsed.scheme != "https" or parsed.netloc != "res.cloudinary.com":
        return None
    marker = "/raw/upload/"
    if marker not in parsed.path:
        return None
    public_path = parsed.path.split(marker, 1)[1].lstrip("/")
    # Cloudinary delivery URLs may include /v123.../ before the public ID.
    parts = public_path.split("/", 1)
    if len(parts) == 2 and re.fullmatch(r"v\d+", parts[0]):
        public_path = parts[1]
    return unquote(public_path) or None


def book_has_preview_source(book: models.Book) -> bool:
    return bool(getattr(book, "pdf_url", None) and (getattr(book, "pdf_public_id", None) or cloudinary_public_id_from_pdf_url(book.pdf_url)))


def serialize_book(book: models.Book):
    options = [
        {
            "mode": option.mode,
            "print_type": option.print_type,
            "price": option.price,
            "max_copies": option.max_copies,
        }
        for option in book.options
    ]
    return {
        "id": book.id,
        "name": book.name,
        "year": book.year,
        "requires_details": bool(getattr(book, "requires_details", False)),
        "is_pinned": bool(getattr(book, "is_pinned", False)),
        "has_pdf_preview": book_has_preview_source(book),
        "options": options,
    }


def public_book_url(book_id: int) -> str:
    """The single, stable public URL for a catalogue book."""
    return f"{PUBLIC_SITE_URL}/books/{book_id}"


def book_lowest_price(book: models.Book) -> float | None:
    prices = [float(option.price) for option in book.options if option.price is not None]
    return min(prices) if prices else None


def book_seo_description(book: models.Book, price: float | None) -> str:
    details = [f"Buy {book.name} on BatPrint"]
    if book.year:
        details.append(f"for {book.year}")
    details.append("View the available print options and place your order online")
    if price is not None:
        details.append(f"from ₹{price:g}")
    return ". ".join(details) + "."


def render_public_book_page(book: models.Book, related_books: list[models.Book]) -> str:
    """Render crawlable product HTML for the Vercel product-page rewrite."""
    price = book_lowest_price(book)
    canonical = public_book_url(book.id)
    title_parts = [book.name]
    if book.year:
        title_parts.append(book.year)
    page_title = " – ".join(title_parts) + " | BatPrint"
    description = book_seo_description(book, price)
    product_schema = {
        "@context": "https://schema.org", "@type": "Product", "name": book.name,
        "description": description, "sku": str(book.id),
        "brand": {"@type": "Brand", "name": "BatPrint"}, "url": canonical,
    }
    if price is not None:
        product_schema["offers"] = {"@type": "Offer", "price": f"{price:.2f}", "priceCurrency": "INR", "url": canonical}

    option_rows = "".join(
        "<li>" + html_escape((option.mode or "Standard").replace("_", " ").title())
        + " · " + html_escape((option.print_type or "Standard").replace("_", " ").title())
        + f" · ₹{float(option.price):.2f}</li>"
        for option in book.options if option.price is not None
    ) or "<li>Pricing is available in the BatPrint catalogue.</li>"
    related_links = "".join(
        f'<li><a href="/books/{related.id}">{html_escape(related.name)}</a></li>' for related in related_books
    )
    related_section = f"<section><h2>More {html_escape(book.year)} books</h2><ul>{related_links}</ul></section>" if related_links else ""
    year_markup = f"<dt>Catalogue year</dt><dd>{html_escape(book.year)}</dd>" if book.year else ""
    price_markup = f"<dt>Starting price</dt><dd>₹{price:.2f}</dd>" if price is not None else ""
    schema_json = json.dumps(product_schema, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html_escape(page_title)}</title><meta name="description" content="{html_escape(description, quote=True)}">
<link rel="canonical" href="{html_escape(canonical, quote=True)}"><meta name="robots" content="index,follow">
<meta property="og:type" content="product"><meta property="og:site_name" content="BatPrint"><meta property="og:title" content="{html_escape(page_title, quote=True)}"><meta property="og:description" content="{html_escape(description, quote=True)}"><meta property="og:url" content="{html_escape(canonical, quote=True)}"><meta name="twitter:card" content="summary">
<script type="application/ld+json">{schema_json}</script><style>body{{margin:0;background:#090909;color:#f6f6f6;font:16px/1.55 system-ui,sans-serif}}main{{max-width:760px;margin:auto;padding:48px 24px}}a{{color:#facc15}}.eyebrow{{color:#facc15;font-weight:700;text-transform:uppercase;font-size:.8rem;letter-spacing:.1em}}.card{{margin:24px 0;padding:24px;border:1px solid #2b2b2b;border-radius:16px;background:#121212}}dt{{color:#a3a3a3}}dd{{margin:0 0 16px;font-weight:600}}.button{{display:inline-block;background:#facc15;color:#111;padding:12px 18px;border-radius:10px;text-decoration:none;font-weight:700}}</style></head>
<body><main><a href="/">← Back to BatPrint catalogue</a><p class="eyebrow">BatPrint book catalogue</p><h1>{html_escape(book.name)}</h1><p>{html_escape(description)}</p><div class="card"><h2>Book details</h2><dl>{year_markup}{price_markup}</dl><h2>Available print options</h2><ul>{option_rows}</ul></div><a class="button" href="/">Choose options and add to cart</a>{related_section}</main></body></html>"""


def serialize_admin_book(book: models.Book, db: Session | None = None):
    suggested_prices = get_suggested_book_prices(getattr(book, "page_count", None), db) if db else []
    return {
        "id": book.id,
        "name": book.name,
        "year": book.year,
        "is_active": book.is_active,
        "requires_details": bool(getattr(book, "requires_details", False)),
        "is_pinned": bool(getattr(book, "is_pinned", False)),
        "has_pdf_preview": bool(getattr(book, "pdf_url", None)),
        "page_count": getattr(book, "page_count", None),
        "suggested_prices": suggested_prices,
        "options": [
            {
                "id": option.id,
                "book_id": option.book_id,
                "mode": option.mode,
                "print_type": option.print_type,
                "price": option.price,
                "max_copies": option.max_copies,
            }
            for option in book.options
        ],
    }


def is_custom_pdf_item(item: models.OrderItem) -> bool:
    return item.item_type == "pdf" or bool(item.stored_filename)


def order_item_file_name(item: models.OrderItem) -> str:
    return item.original_filename or item.item_name or "Custom PDF"


def serialize_banner(banner: models.Banner):
    return {
        "id": banner.id,
        "image_url": banner.image_url,
        "title": banner.title,
        "subtitle": banner.subtitle,
        "link": banner.link,
        "clickable": bool(banner.clickable),
        "active": bool(banner.active),
        "created_at": banner.created_at.isoformat() if banner.created_at else None,
    }


def normalize_external_link(link: str | None) -> str | None:
    normalized = (link or "").strip()
    if not normalized:
        return None
    if normalized.startswith(("http://", "https://")):
        return normalized
    # A site-relative path (e.g. /refer-and-earn) points inside the app and must not be turned into a web address.
    if normalized.startswith("/") and not normalized.startswith("//"):
        return normalized
    return f"https://{normalized.lstrip('/')}"


def serialize_upload(upload: models.Upload):
    return {
        "id": upload.id,
        "stored_filename": upload.stored_filename,
        "original_filename": upload.original_filename,
        "file_path": upload.file_path,
        "total_pages": upload.total_pages,
        "mode": upload.mode,
        "print_type": upload.print_type,
        "quantity": upload.copies,
        "copies": upload.copies,
        "calculated_price": upload.calculated_price,
    }


def serialize_cart_item(item: models.CartItem):
    item_name = item.item_name
    if not item_name and item.book:
        item_name = item.book.name
    if not item_name and item.upload:
        item_name = item.upload.original_filename or item.upload.stored_filename

    return {
        "id": item.id,
        "item_type": item.item_type,
        "book_id": item.book_id,
        "upload_id": item.upload_id,
        "item_name": item_name or "",
        "mode": item.mode,
        "print_type": item.print_type,
        "quantity": item.quantity,
        "unit_price": item.unit_price,
        "total_price": item.total_price or item.calculated_price,
        "leave_date": item.leave_date,
        "leave_to_date": item.leave_to_date,
        "request_reason": item.request_reason,
        "delivery_speed": item.delivery_speed or "standard",
        "delivery_price_per_book": item.delivery_price_per_book or 0,
        "delivery_estimated": item.delivery_estimated,
        "delivery_total_charge": item.delivery_total_charge or 0,
        "upload": serialize_upload(item.upload) if item.upload else None,
    }


def serialize_order_item(item: models.OrderItem, include_internal: bool = False):
    item_name = item.item_name
    if not item_name and item.book:
        item_name = item.book.name
    if not item_name and item.upload:
        item_name = item.upload.original_filename or item.upload.stored_filename

    payload = {
        "id": item.id,
        "item_type": item.item_type,
        "book_id": item.book_id,
        "upload_id": item.upload_id,
        "item_name": item_name or "",
        "stored_filename": item.stored_filename,
        "original_filename": item.original_filename,
        "total_pages": item.total_pages,
        "mode": item.mode,
        "print_type": item.print_type,
        "quantity": item.quantity,
        "unit_price": item.unit_price,
        "total_price": item.total_price or item.calculated_price,
        "printed": item.printed,
        "leave_date": item.leave_date,
        "leave_to_date": item.leave_to_date,
        "request_reason": item.request_reason,
        "delivery_speed": item.delivery_speed or "standard",
        "delivery_price_per_book": item.delivery_price_per_book or 0,
        "delivery_estimated": item.delivery_estimated,
        "delivery_total_charge": item.delivery_total_charge or 0,
    }
    if include_internal:
        payload.update({
            "customer_unit_price": item.customer_unit_price or item.unit_price,
            "customer_total_price": item.customer_total_price or item.total_price or item.calculated_price,
            "vendor_unit_price": item.vendor_unit_price,
            "vendor_total_cost": item.vendor_total_cost,
            "profit": item.profit,
        })
    return payload


def serialize_order(order: models.Order, include_user: bool = False, include_verification: bool | None = None):
    # Customer payloads (the default) never include internal review data. Admin routes pass include_user=True,
    # which also includes the verification/audit fields; the delivery role opts out explicitly.
    if include_verification is None:
        include_verification = include_user
    batch = order.batch if hasattr(order, "batch") and order.batch else None
    payload = {
        "id": order.id,
        "user_name": order.user_name,
        "phone_number": order.phone_number,
        "college_id": getattr(order, "college_id", None),
        "hostel": order.hostel,
        "block": getattr(order, "block", None),
        "room_number": getattr(order, "room_number", None),
        "delivery_address": getattr(order, "delivery_address", None),
        "delivery_type": order.delivery_type,
        "hostel_name": order.hostel_name,
        "contact_number": order.contact_number,
        "alternate_contact_number": order.alternate_contact_number,
        "amount": order.amount,
        "total_amount": order.total_amount,
        "unique_amount": order.unique_amount,
        "subtotal_amount": getattr(order, "subtotal_amount", None) or order.total_amount,
        "coupon_code": getattr(order, "coupon_code", None),
        "coupon_discount": getattr(order, "coupon_discount", 0) or 0,
        "delivery_upgrade_total": getattr(order, "delivery_upgrade_total", 0) or 0,
        "priority_fulfilment_status": getattr(order, "priority_fulfilment_status", None),
        "wallet_amount": paise_to_rupees(getattr(order, "wallet_amount_paise", 0)),
        "payment_status": order.payment_status,
        "payment_method": order.payment_method,
        "utr": order.utr,
        "utr_number": getattr(order, "utr_number", None) or order.utr,
        "transaction_id": order.transaction_id,
        "status": order.status,
        "payment_status": "paid",
        "batch_id": batch.batch_id if batch else None,
        "batch_ref_id": getattr(order, "batch_ref_id", None),
        "printing_started_at": order.printing_started_at.isoformat() if getattr(order, "printing_started_at", None) else None,
        "delivery_ready_at": order.delivery_ready_at.isoformat() if getattr(order, "delivery_ready_at", None) else None,
        "delivered_at": order.delivered_at.isoformat() if getattr(order, "delivered_at", None) else None,
        "payment_started_at": order.payment_started_at.isoformat() if order.payment_started_at else None,
        "expires_at": order.expires_at.isoformat() if order.expires_at else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "items": [serialize_order_item(item, include_internal=include_user) for item in order.items],
    }
    if order.status == "rejected":
        payload["status_message"] = CUSTOMER_REJECTED_MESSAGE
    if include_verification:
        payload.update({
            "fraud_flag": bool(order.fraud_flag),
            "verification_notes": order.verification_notes,
            "payment_submitted_at": iso_utc(order.payment_submitted_at),
            "verified_at": iso_utc(order.verified_at),
            "verified_by": order.verified_by,
            "rejected_at": iso_utc(order.rejected_at),
            "rejected_by": order.rejected_by,
            "rejection_reason": order.rejection_reason,
            "admin_notes": order.admin_notes,
        })
    if include_user:
        payload.update({
            "vendor_total_cost": order.vendor_total_cost,
            "profit": order.profit,
        })
        payload["user"] = {
            "id": order.user.id if order.user else None,
            "username": order.user.username if order.user else "",
            "phone_number": order.user.phone_number if order.user else None,
            "hostel": order.user.hostel if order.user else None,
            "alternate_phone": order.user.alternate_phone if order.user else None,
        }
    return payload


def normalize_coupon_code(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().upper()
    return normalized or None


def serialize_coupon(coupon: models.Coupon):
    return {
        "id": coupon.id,
        "code": coupon.code,
        "discount_type": coupon.discount_type,
        "discount_value": coupon.discount_value,
        "usage_type": coupon.usage_type,
        "max_uses": coupon.max_uses,
        "remaining_uses": coupon.remaining_uses,
        "min_cart_value": coupon.min_cart_value or 0,
        "max_cart_value": coupon.max_cart_value,
        "status": coupon.status,
        "total_uses": coupon.total_uses or 0,
        "revenue_generated": coupon.revenue_generated or 0,
        "total_discount_given": coupon.total_discount_given or 0,
        "created_at": coupon.created_at.isoformat() if coupon.created_at else None,
        "updated_at": coupon.updated_at.isoformat() if coupon.updated_at else None,
    }


def calculate_coupon_discount(coupon: models.Coupon, subtotal: float) -> float:
    if coupon.discount_type == "percentage":
        discount = subtotal * (coupon.discount_value / 100)
    else:
        discount = coupon.discount_value
    return round(min(max(discount, 0), subtotal), 2)


def format_coupon_amount(value: float | int | None) -> str:
    amount = float(value or 0)
    if amount.is_integer():
        return f"{amount:,.0f}"
    return f"{amount:,.2f}".rstrip("0").rstrip(".")


def validate_coupon_for_user(
    db: Session,
    code: str | None,
    user_id: int,
    subtotal: float,
    *,
    exclude_order_id: int | None = None,
    lock_for_update: bool = False,
):
    normalized_code = normalize_coupon_code(code)
    if not normalized_code:
        raise HTTPException(status_code=400, detail="Please enter a coupon code.")

    coupon_query = db.query(models.Coupon).filter(models.Coupon.code == normalized_code)
    if lock_for_update:
        coupon_query = coupon_query.with_for_update()
    coupon = coupon_query.first()
    if not coupon or coupon.status == "deleted":
        raise HTTPException(status_code=404, detail="Coupon does not exist.")
    if coupon.status == "inactive":
        raise HTTPException(status_code=400, detail="Coupon is inactive.")
    if coupon.status == "expired":
        raise HTTPException(status_code=400, detail="Coupon has expired.")
    if coupon.usage_type == "limited" and (coupon.remaining_uses or 0) <= 0:
        coupon.status = "expired"
        db.commit()
        raise HTTPException(status_code=400, detail="This coupon has reached its usage limit.")
    minimum_cart_value = float(coupon.min_cart_value or 0)
    if subtotal < minimum_cart_value:
        raise HTTPException(
            status_code=400,
            detail=f"Minimum cart value of ₹{format_coupon_amount(minimum_cart_value)} is required to use this coupon.",
        )
    if coupon.max_cart_value is not None and subtotal > float(coupon.max_cart_value):
        raise HTTPException(
            status_code=400,
            detail=f"Cart value must be ₹{format_coupon_amount(coupon.max_cart_value)} or less to use this coupon.",
        )

    redemption_query = db.query(models.CouponRedemption).filter(
        models.CouponRedemption.coupon_id == coupon.id,
        models.CouponRedemption.user_id == user_id,
    )
    if exclude_order_id is not None:
        redemption_query = redemption_query.filter(models.CouponRedemption.order_id != exclude_order_id)
    if redemption_query.first():
        raise HTTPException(status_code=400, detail="You have already used this coupon.")

    discount = calculate_coupon_discount(coupon, subtotal)
    if discount <= 0:
        raise HTTPException(status_code=400, detail="This coupon is not applicable to the current cart.")

    return {
        "coupon": coupon,
        "code": coupon.code,
        "subtotal": round(subtotal, 2),
        "discount": discount,
        "final_total": round(subtotal - discount, 2),
        "savings": discount,
    }


def apply_coupon_to_order(db: Session, coupon_result: dict, user_id: int, order_id: int):
    coupon = coupon_result["coupon"]
    if coupon.usage_type == "limited":
        coupon.remaining_uses = max((coupon.remaining_uses or 0) - 1, 0)
        if coupon.remaining_uses == 0:
            coupon.status = "expired"
    coupon.total_uses = (coupon.total_uses or 0) + 1
    coupon.revenue_generated = (coupon.revenue_generated or 0) + coupon_result["final_total"]
    coupon.total_discount_given = (coupon.total_discount_given or 0) + coupon_result["discount"]
    coupon.updated_at = datetime.now(timezone.utc)
    db.add(
        models.CouponRedemption(
            coupon_id=coupon.id,
            user_id=user_id,
            order_id=order_id,
            code=coupon.code,
            subtotal_amount=coupon_result["subtotal"],
            discount_amount=coupon_result["discount"],
            final_amount=coupon_result["final_total"],
        )
    )


def get_setting_value(db: Session, key: str, default: str | None = None) -> str | None:
    setting = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
    return setting.value if setting else default


def set_setting_value(db: Session, key: str, value: str):
    setting = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
    if not setting:
        setting = models.AppSetting(key=key, value=value)
        db.add(setting)
    else:
        setting.value = value
    db.commit()
    db.refresh(setting)
    return setting


def get_delivery_configuration(db: Session) -> dict:
    raw = get_setting_value(db, DELIVERY_CONFIG_SETTING_KEY)
    if not raw:
        return json.loads(json.dumps(DEFAULT_DELIVERY_CONFIG))
    try:
        configured = json.loads(raw)
    except (TypeError, ValueError):
        configured = {}
    result = json.loads(json.dumps(DEFAULT_DELIVERY_CONFIG))
    for speed in DELIVERY_SPEEDS:
        if isinstance(configured.get(speed), dict):
            result[speed].update(configured[speed])
        result[speed]["price"] = max(0.0, float(result[speed].get("price") or 0))
        result[speed]["estimated"] = str(result[speed].get("estimated") or DEFAULT_DELIVERY_CONFIG[speed]["estimated"]).strip()
        result[speed]["enabled"] = bool(result[speed].get("enabled")) or speed == "standard"
    result["standard"]["price"] = 0.0
    result["standard"]["enabled"] = True
    return result


def delivery_snapshot(db: Session, speed: str, quantity: int) -> dict:
    configuration = get_delivery_configuration(db)
    selected = configuration.get(speed)
    if not selected:
        raise HTTPException(status_code=422, detail="Invalid delivery speed.")
    if not selected["enabled"]:
        raise HTTPException(status_code=409, detail=f"{speed.title()} delivery is currently unavailable.")
    unit_price = float(selected["price"])
    return {
        "speed": speed,
        "price_per_book": unit_price,
        "estimated": selected["estimated"],
        "total_charge": round(unit_price * quantity, 2),
    }


def validate_upi_id(value: str | None) -> str:
    normalized = (value or "").strip()
    if not normalized or not UPI_ID_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="Please enter a valid UPI ID.")
    return normalized


def validate_footer_contact_number(value: str | None) -> str:
    normalized = (value or "").strip().replace(" ", "").replace("-", "")
    if not normalized.isdigit() or len(normalized) != 10:
        raise HTTPException(status_code=422, detail="Enter a valid 10-digit footer contact number.")
    return normalized


def get_footer_contact_number(db: Session) -> str:
    return get_setting_value(db, FOOTER_CONTACT_SETTING_KEY, DEFAULT_FOOTER_CONTACT_NUMBER) or DEFAULT_FOOTER_CONTACT_NUMBER


def get_active_upi_id(db: Session) -> str | None:
    configured_upi = get_setting_value(db, PAYMENT_UPI_SETTING_KEY)
    if configured_upi:
        return configured_upi
    if DEFAULT_PAYMENT_UPI_ID and UPI_ID_PATTERN.fullmatch(DEFAULT_PAYMENT_UPI_ID):
        return DEFAULT_PAYMENT_UPI_ID
    return None


def require_active_upi_id(db: Session) -> str:
    upi_id = get_active_upi_id(db)
    if not upi_id:
        raise HTTPException(status_code=503, detail="Payment details are temporarily unavailable. Please try again.")
    return upi_id


def seed_payment_settings(db: Session):
    if DEFAULT_PAYMENT_UPI_ID and UPI_ID_PATTERN.fullmatch(DEFAULT_PAYMENT_UPI_ID):
        existing_upi = get_setting_value(db, PAYMENT_UPI_SETTING_KEY)
        if not existing_upi:
            set_setting_value(db, PAYMENT_UPI_SETTING_KEY, DEFAULT_PAYMENT_UPI_ID)


def local_upload_path(url: str | None) -> Path | None:
    """Resolve only legacy /uploads URLs; never accept an arbitrary filesystem path."""
    if not url or not url.startswith("/uploads/"):
        return None
    filename = Path(url).name
    if not filename or filename in {".", ".."}:
        return None
    return UPLOAD_DIR / filename


def generate_system_password() -> str:
    return hash_password(uuid.uuid4().hex)


def build_unique_username(base_username: str, phone_number: str, db: Session) -> str:
    normalized_base = sanitize_username(base_username).replace(" ", "_") or "user"
    candidate = normalized_base
    counter = 1
    while db.query(models.User).filter(models.User.username == candidate).first():
        candidate = f"{normalized_base}_{phone_number[-4:]}_{counter}"
        counter += 1
    return candidate


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None) -> str | None:
    """ISO string with an explicit UTC offset (DateTime columns are stored naive, in UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def serialize_delivery_order(order: models.Order):
    """Restricted work-order view used by operational staff.

    Keep all financial, payment-reference, fraud, coupon, and profit data out of
    this payload.  Admins continue to use the separate admin serializer.
    """
    batch = order.batch if hasattr(order, "batch") and order.batch else None
    return {
        "id": order.id,
        "user_name": order.user_name,
        "phone_number": order.phone_number,
        "college_id": getattr(order, "college_id", None),
        "hostel": order.hostel,
        "block": getattr(order, "block", None),
        "room_number": getattr(order, "room_number", None),
        "delivery_address": getattr(order, "delivery_address", None),
        "delivery_type": order.delivery_type,
        "hostel_name": order.hostel_name,
        "contact_number": order.contact_number,
        "alternate_contact_number": order.alternate_contact_number,
        "status": order.status,
        "batch_id": batch.batch_id if batch else None,
        "created_at": iso_utc(order.created_at),
        "printing_started_at": iso_utc(order.printing_started_at),
        "delivery_ready_at": iso_utc(order.delivery_ready_at),
        "delivered_at": iso_utc(order.delivered_at),
        "priority_fulfilment_status": getattr(order, "priority_fulfilment_status", None),
        "items": [
            {
                "id": item.id,
                "item_type": item.item_type,
                "item_name": item.item_name or (item.book.name if item.book else ""),
                "total_pages": item.total_pages,
                "mode": item.mode,
                "print_type": item.print_type,
                "quantity": item.quantity,
                "printed": item.printed,
                "leave_date": item.leave_date,
                "leave_to_date": item.leave_to_date,
                "request_reason": item.request_reason,
                "delivery_speed": item.delivery_speed or "standard",
                "delivery_estimated": item.delivery_estimated,
            }
            for item in order.items
        ],
    }

def serialize_support_message(message: models.SupportMessage):
    return {
        "id": message.id,
        "user_id": message.user_id,
        "sender_role": message.sender_role,
        "message": message.message,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def serialize_support_thread(thread: models.SupportThread, include_user: bool = False):
    payload = {
        "id": thread.id,
        "status": thread.status,
        "created_at": thread.created_at.isoformat() if thread.created_at else None,
        "updated_at": thread.updated_at.isoformat() if thread.updated_at else None,
        "messages": [serialize_support_message(message) for message in thread.messages],
    }
    if include_user:
        payload["username"] = thread.user.username if thread.user else ""
        payload["user"] = {
            "id": thread.user.id if thread.user else None,
            "username": thread.user.username if thread.user else "",
        }
    return payload


def cleanup_order_upload_files(order: models.Order, db: Session):
    deleted_files = 0
    for item in order.items:
        if not item.stored_filename:
            continue

        file_path = UPLOAD_DIR / item.stored_filename
        if file_path.exists():
            try:
                file_path.unlink()
                deleted_files += 1
            except OSError:
                logger.warning("failed to delete uploaded file path=%s order_id=%s", file_path, order.id)

        item.stored_filename = None
        if item.upload:
            item.upload.stored_filename = None
            item.upload.file_path = None

    return deleted_files

# -----------------------------
# ROOT
# -----------------------------

@app.get("/")
def root():
    return {"message": "Batman backend running"}


@app.get("/health")
@app.get("/health/", include_in_schema=False)
def health_check():
    if not app.state.ready:
        return JSONResponse(status_code=503, content={"status": "initializing"})
    return {
        "status": "ok",
        "database_ready": True,
        "pdf_upload_configured": bool(os.getenv("CLOUDINARY_URL", "").strip()),
    }


@app.get("/payment-settings")
def get_public_payment_settings(db: Session = Depends(get_db)):
    return {"upi_id": require_active_upi_id(db)}


@app.get("/contact-settings")
def get_public_contact_settings(db: Session = Depends(get_db)):
    return {"phone_number": get_footer_contact_number(db)}


@app.get("/delivery-options")
def get_public_delivery_options(db: Session = Depends(get_db)):
    return {"options": get_delivery_configuration(db)}


@app.get("/admin/faster-delivery/settings")
def get_faster_delivery_settings(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_admin_user)):
    return {"options": get_delivery_configuration(db)}


@app.put("/admin/faster-delivery/settings")
def update_faster_delivery_settings(
    payload: schemas.DeliveryConfigurationUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    configuration = {
        "standard": {"price": 0.0, "estimated": payload.standard_estimated.strip(), "enabled": True},
        "faster": {"price": payload.faster_price, "estimated": payload.faster_estimated.strip(), "enabled": payload.faster_enabled},
        "fastest": {"price": payload.fastest_price, "estimated": payload.fastest_estimated.strip(), "enabled": payload.fastest_enabled},
    }
    set_setting_value(db, DELIVERY_CONFIG_SETTING_KEY, json.dumps(configuration))
    return {"options": get_delivery_configuration(db), "message": "Faster delivery settings updated."}


@app.get("/admin/settings/payment")
def get_admin_payment_settings(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return {"upi_id": get_active_upi_id(db) or "", "footer_contact_number": get_footer_contact_number(db)}


@app.put("/admin/settings/payment")
def update_admin_payment_settings(
    payload: schemas.PaymentSettingsUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    upi_id = validate_upi_id(payload.upi_id) if payload.upi_id is not None else get_active_upi_id(db)
    contact_number = validate_footer_contact_number(payload.footer_contact_number) if payload.footer_contact_number is not None else get_footer_contact_number(db)
    if payload.upi_id is not None:
        set_setting_value(db, PAYMENT_UPI_SETTING_KEY, upi_id)
    if payload.footer_contact_number is not None:
        set_setting_value(db, FOOTER_CONTACT_SETTING_KEY, contact_number)
    return {"upi_id": upi_id or "", "footer_contact_number": contact_number, "message": "Settings updated successfully."}


@app.get("/admin/settings/pdf-pricing")
def get_admin_pdf_pricing_settings(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return get_pdf_pricing_settings(db)


@app.put("/admin/settings/pdf-pricing")
def update_admin_pdf_pricing_settings(
    payload: schemas.PdfPricingSettingsUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    settings = set_pdf_pricing_settings(db, payload)
    sync_result = update_all_book_price_suggestions(db)
    db.commit()
    return {
        **settings,
        **sync_result,
        "message": "Prices updated successfully.",
    }


@app.post("/signup")
def signup(user: schemas.UserCreate, db: Session = Depends(get_db)):
    username = sanitize_username(user.username)
    existing_user = db.query(models.User).filter(models.User.username == username).first()
    if existing_user:
        raise HTTPException(status_code=409, detail="Username already exists")

    hashed_password = hash_password(user.password)
    new_user = models.User(username=username, password_hash=hashed_password, password=hashed_password)
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        logger.exception("signup failed integrity error username=%s", username)
        raise HTTPException(status_code=409, detail="Username already exists")
    except Exception:
        db.rollback()
        logger.exception("signup failed username=%s", username)
        raise HTTPException(status_code=500, detail="Unable to create account")
    logger.info("signup success username=%s", username)
    if user.referral_code:
        # Attribution must never break signup: a bad or unusable code is simply ignored.
        try:
            attribute_referral(db, new_user, user.referral_code)
        except Exception:
            db.rollback()
            logger.exception("referral attribution failed username=%s", username)
    return {"message": "User created"}


@app.post("/auth/signup")
def signup_alias(user: schemas.UserCreate, db: Session = Depends(get_db)):
    return signup(user=user, db=db)


@app.post("/signup/")
def signup_slash_alias(user: schemas.UserCreate, db: Session = Depends(get_db)):
    return signup(user=user, db=db)


@app.post("/auth/signup/")
def signup_auth_slash_alias(user: schemas.UserCreate, db: Session = Depends(get_db)):
    return signup(user=user, db=db)


@app.post("/login")
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    username = sanitize_username(form_data.username)
    login_key = get_login_key(request, username)

    if is_rate_limited(login_key):
        logger.warning("login rate limited username=%s client=%s", username, request.client.host if request.client else "unknown")
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")

    logger.info("login attempt username=%s client=%s", username, request.client.host if request.client else "unknown")
    db_user = db.query(models.User).filter(models.User.username == username).first()
    if not db_user:
        record_failed_login(login_key)
        logger.warning("login failed unknown username=%s client=%s", username, request.client.host if request.client else "unknown")
        raise HTTPException(status_code=404, detail="No user found. Please sign up.")
    stored_password = db_user.password_hash or db_user.password
    if not verify_password(form_data.password, stored_password):
        record_failed_login(login_key)
        logger.warning("login failed bad password username=%s client=%s", username, request.client.host if request.client else "unknown")
        raise HTTPException(status_code=401, detail="Incorrect password.")

    if not is_password_hashed(stored_password):
        hashed_password = hash_password(form_data.password)
        db_user.password_hash = hashed_password
        db_user.password = hashed_password
        db.commit()
        db.refresh(db_user)
        logger.info("login upgraded legacy password hash username=%s", username)
    elif db_user.password != db_user.password_hash:
        db_user.password = db_user.password_hash
        db.commit()
        db.refresh(db_user)

    clear_failed_logins(login_key)

    token = create_access_token(
        data={
            "sub": str(db_user.id),
            "role": db_user.role,
            "username": db_user.username,
        }
    )
    logger.info("login success username=%s role=%s client=%s", db_user.username, db_user.role, request.client.host if request.client else "unknown")
    return {"access_token": token, "token_type": "bearer"}


@app.post("/auth/login")
def login_alias(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    return login(request=request, form_data=form_data, db=db)


@app.post("/login/")
def login_slash_alias(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    return login(request=request, form_data=form_data, db=db)


@app.post("/auth/login/")
def login_auth_slash_alias(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    return login(request=request, form_data=form_data, db=db)


@app.get("/me")
def me(current_user: models.User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "role": current_user.role,
        "phone_number": current_user.phone_number,
        "hostel": current_user.hostel,
        "alternate_phone": current_user.alternate_phone,
        "created_at": current_user.created_at.isoformat() if current_user.created_at else None,
    }


@app.get("/books")
def get_books(db: Session = Depends(get_db)):
    books = (
        db.query(models.Book)
        .options(joinedload(models.Book.options))
        .filter(models.Book.is_active.is_(True))
        .order_by(models.Book.is_pinned.desc(), models.Book.name.asc())
        .all()
    )
    return [serialize_book(book) for book in books]


@app.get("/seo/books/{book_id}", response_class=HTMLResponse, include_in_schema=False)
def get_public_book_page(book_id: int, db: Session = Depends(get_db)):
    """Public, server-rendered product page used at batprint.vercel.app/books/:id."""
    book = (db.query(models.Book).options(joinedload(models.Book.options))
            .filter(models.Book.id == book_id, models.Book.is_active.is_(True)).first())
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    related_books = []
    if book.year:
        related_books = (db.query(models.Book).filter(models.Book.is_active.is_(True), models.Book.year == book.year, models.Book.id != book.id)
                         .order_by(models.Book.name.asc()).limit(6).all())
    return HTMLResponse(render_public_book_page(book, related_books))


@app.get("/seo/sitemap.xml", response_class=Response, include_in_schema=False)
def get_public_sitemap(db: Session = Depends(get_db)):
    """Dynamic sitemap: only the public homepage and active catalogue products."""
    books = db.query(models.Book.id).filter(models.Book.is_active.is_(True)).order_by(models.Book.id.asc()).all()
    urls = [f"<url><loc>{escape(PUBLIC_SITE_URL + '/')}</loc></url>"]
    urls.extend(f"<url><loc>{escape(public_book_url(book_id))}</loc></url>" for (book_id,) in books)
    document = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>"
    return Response(content=document, media_type="application/xml")


@app.get("/book-options/{book_id}")
def get_book_options(book_id: int, db: Session = Depends(get_db)):
    options = db.query(models.BookOption).filter(models.BookOption.book_id == book_id).all()
    return [
        {
            "mode": option.mode,
            "print_type": option.print_type,
            "price": option.price,
            "max_copies": option.max_copies,
        }
        for option in options
    ]


@app.get("/books/{book_id}/pdf-preview")
@app.get("/books/{book_id}/preview-page")
def get_book_pdf_preview(
    book_id: int,
    page: int = Query(default=1, ge=1),
    db: Session = Depends(get_db),
):
    book = (
        db.query(models.Book)
        .filter(models.Book.id == book_id, models.Book.is_active.is_(True))
        .first()
    )
    if not book or not book_has_preview_source(book):
        raise HTTPException(status_code=404, detail="Preview unavailable")

    if not book.pdf_public_id:
        book.pdf_public_id = cloudinary_public_id_from_pdf_url(book.pdf_url)
        if not book.pdf_public_id:
            raise HTTPException(status_code=404, detail="Preview unavailable")
        try:
            if not book.page_count:
                book.page_count = count_pdf_pages_or_raise(get_cached_book_pdf_bytes(book.pdf_public_id))
            db.commit()
        except HTTPException as exc:
            db.rollback()
            logger.exception("legacy PDF preview recovery failed book_id=%s", book.id)
            raise HTTPException(status_code=503, detail="Preview temporarily unavailable") from exc

    available_preview_pages = min(book.page_count or BOOK_PREVIEW_MAX_PAGES, BOOK_PREVIEW_MAX_PAGES)
    if page > available_preview_pages:
        raise HTTPException(status_code=404, detail="Preview page unavailable")

    preview_page = (
        db.query(models.BookPreviewPage)
        .filter(
            models.BookPreviewPage.book_id == book.id,
            models.BookPreviewPage.page_number == page,
        )
        .first()
    )
    if not preview_page:
        # Older Admin uploads can have a Cloudinary PDF but no persisted preview
        # rows. Recreate only the same capped preview pages on first use; this
        # never exposes the source PDF or changes the customer preview scope.
        try:
            ensure_persistent_book_preview_pages(book, db)
        except HTTPException as exc:
            logger.exception("book preview recovery failed book_id=%s", book.id)
            raise HTTPException(status_code=503, detail="Preview temporarily unavailable") from exc
        preview_page = (
            db.query(models.BookPreviewPage)
            .filter(
                models.BookPreviewPage.book_id == book.id,
                models.BookPreviewPage.page_number == page,
            )
            .first()
        )
    if not preview_page:
        raise HTTPException(status_code=404, detail="Preview page unavailable")
    return JSONResponse(
        content={
            "page": page,
            "preview_url": preview_page.preview_url,
            "is_last_preview_page": page == available_preview_pages,
            "has_more_book_pages": (book.page_count or 0) > available_preview_pages,
        },
        headers={"Cache-Control": "private, max-age=900"},
    )


@app.post("/admin/books/previews/backfill")
def backfill_book_previews(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    """Persist previews for books created before upload-time preview generation existed."""
    books = (
        db.query(models.Book)
        .filter(
            models.Book.pdf_url.isnot(None),
            models.Book.pdf_public_id.isnot(None),
            models.Book.page_count.isnot(None),
            models.Book.page_count > 0,
        )
        .all()
    )
    generated_books = 0
    skipped_books = 0
    failures: list[int] = []
    for book in books:
        try:
            before = (
                db.query(models.BookPreviewPage)
                .filter(models.BookPreviewPage.book_id == book.id)
                .count()
            )
            ensure_persistent_book_preview_pages(book, db)
            if before:
                skipped_books += 1
            else:
                generated_books += 1
        except HTTPException:
            db.rollback()
            failures.append(book.id)
            logger.exception("book preview backfill failed book_id=%s", book.id)

    logger.info(
        "admin preview backfill admin_id=%s generated=%s skipped=%s failures=%s",
        current_user.id,
        generated_books,
        skipped_books,
        failures,
    )
    return {
        "generated_books": generated_books,
        "skipped_books": skipped_books,
        "failed_book_ids": failures,
    }


@app.post("/admin/books")
def create_book(
    payload: schemas.BookCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_admin(current_user)
    book = models.Book(
        name=payload.name.strip(),
        year=payload.year.strip(),
        is_active=True,
        requires_details=payload.requires_details,
        is_pinned=payload.is_pinned,
    )
    db.add(book)
    db.commit()
    db.refresh(book)
    logger.info("admin created book admin_id=%s book_id=%s", current_user.id, book.id)
    return serialize_admin_book(book, db)


@app.get("/admin/books")
def get_admin_books(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_admin(current_user)
    books = db.query(models.Book).options(joinedload(models.Book.options)).order_by(models.Book.name.asc()).all()
    return [serialize_admin_book(book, db) for book in books]


@app.put("/admin/books/{book_id}")
def update_book(
    book_id: int,
    payload: schemas.BookUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    if payload.name is not None:
        book.name = payload.name.strip()
    if payload.year is not None:
        book.year = payload.year.strip()
    if payload.is_active is not None:
        book.is_active = payload.is_active
    if payload.requires_details is not None:
        book.requires_details = payload.requires_details
    if payload.is_pinned is not None:
        book.is_pinned = payload.is_pinned

    db.commit()
    db.refresh(book)
    logger.info("admin updated book admin_id=%s book_id=%s", current_user.id, book.id)
    return serialize_admin_book(book, db)


@app.post("/admin/books/{book_id}/pdf")
async def upload_book_pdf(
    book_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    book = db.query(models.Book).options(joinedload(models.Book.options)).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    filename = file.filename or ""
    if file.content_type != "application/pdf" and not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a PDF file.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Please upload a PDF file.")

    page_count = count_pdf_pages_or_raise(pdf_bytes)
    upload_result = upload_book_pdf_to_cloudinary(book.id, pdf_bytes)
    preview_pages = generate_book_preview_pages(book.id, pdf_bytes, page_count)

    book.pdf_url = upload_result["pdf_url"]
    book.pdf_public_id = upload_result["pdf_public_id"]
    book.page_count = page_count
    replace_book_preview_pages(db, book.id, preview_pages)
    ensure_book_price_suggestions(book, db)
    db.commit()
    db.refresh(book)
    logger.info("admin uploaded book pdf admin_id=%s book_id=%s pages=%s", current_user.id, book.id, page_count)
    return serialize_admin_book(book, db)


@app.delete("/admin/books/{book_id}")
def delete_book(
    book_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    has_existing_references = (
        db.query(models.CartItem.id).filter(models.CartItem.book_id == book_id).first()
        or db.query(models.OrderItem.id).filter(models.OrderItem.book_id == book_id).first()
    )
    if has_existing_references:
        book.is_active = False
        db.commit()
        logger.info("admin archived referenced book admin_id=%s book_id=%s", current_user.id, book_id)
        return {"message": "Book archived because it is used in existing orders", "archived": True}

    db.delete(book)
    db.commit()
    logger.info("admin deleted book admin_id=%s book_id=%s", current_user.id, book_id)
    return {"message": "Book deleted", "archived": False}

@app.get("/api/banners")
def get_banners(
    include_all: bool = False,
    db: Session = Depends(get_db),
):
    query = db.query(models.Banner)
    if not include_all:
        query = query.filter(models.Banner.active.is_(True))
    banners = query.order_by(models.Banner.created_at.desc()).all()
    return JSONResponse(
        content=[serialize_banner(banner) for banner in banners],
        headers={"Cache-Control": "public, max-age=60, stale-while-revalidate=300"},
    )


@app.get("/admin/banners")
def get_admin_banners(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    banners = db.query(models.Banner).order_by(models.Banner.created_at.desc()).all()
    return [serialize_banner(banner) for banner in banners]


@app.post("/admin/banners")
async def create_banner(
    image: UploadFile = File(...),
    title: str | None = Form(None),
    subtitle: str | None = Form(None),
    link: str | None = Form(None),
    clickable: bool = Form(False),
    active: bool = Form(True),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    image_url = upload_image_to_cloudinary(await image.read(), image.filename or "banner-image", "batprint/banners")
    banner = models.Banner(
        id=uuid.uuid4().hex,
        image_url=image_url,
        title=(title or "").strip() or None,
        subtitle=(subtitle or "").strip() or None,
        link=normalize_external_link(link),
        clickable=clickable,
        active=active,
    )
    db.add(banner)
    db.commit()
    db.refresh(banner)
    logger.info("admin created banner admin_id=%s banner_id=%s", current_user.id, banner.id)
    return serialize_banner(banner)


@app.put("/admin/banners/{banner_id}")
async def update_banner(
    banner_id: str,
    image: UploadFile | None = File(None),
    title: str | None = Form(None),
    subtitle: str | None = Form(None),
    link: str | None = Form(None),
    clickable: bool | None = Form(None),
    active: bool | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    banner = db.query(models.Banner).filter(models.Banner.id == banner_id).first()
    if not banner:
        raise HTTPException(status_code=404, detail="Banner not found")

    if image is not None and image.filename:
        banner.image_url = upload_image_to_cloudinary(await image.read(), image.filename, "batprint/banners")

    if title is not None:
        banner.title = title.strip() or None
    if subtitle is not None:
        banner.subtitle = subtitle.strip() or None
    if link is not None:
        banner.link = normalize_external_link(link)
    if clickable is not None:
        banner.clickable = clickable
    if active is not None:
        banner.active = active

    db.commit()
    db.refresh(banner)
    logger.info("admin updated banner admin_id=%s banner_id=%s", current_user.id, banner.id)
    return serialize_banner(banner)


@app.delete("/admin/banners/{banner_id}")
def delete_banner(
    banner_id: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    banner = db.query(models.Banner).filter(models.Banner.id == banner_id).first()
    if not banner:
        raise HTTPException(status_code=404, detail="Banner not found")

    db.delete(banner)
    db.commit()

    logger.info("admin deleted banner admin_id=%s banner_id=%s", current_user.id, banner_id)
    return {"message": "Banner deleted"}


@app.get("/admin/assets/local-image-report")
def local_image_report(
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_admin_user),
):
    """List legacy database image references without exposing server filesystem paths."""
    banners = [banner.id for banner in db.query(models.Banner).all() if local_upload_path(banner.image_url)]
    previews = [page.id for page in db.query(models.BookPreviewPage).all() if local_upload_path(page.preview_url)]
    return {"legacy_banner_count": len(banners), "legacy_preview_count": len(previews), "banner_ids": banners, "preview_ids": previews}


@app.post("/admin/assets/migrate-local-images")
def migrate_local_images_to_cloudinary(
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_admin_user),
):
    """Migrate surviving legacy images while deliberately retaining their source files."""
    migrated = {"banners": 0, "previews": 0}
    unavailable = []
    for banner in db.query(models.Banner).all():
        source = local_upload_path(banner.image_url)
        if not source:
            continue
        if not source.is_file():
            unavailable.append({"type": "banner", "id": banner.id})
            continue
        try:
            banner.image_url = upload_image_to_cloudinary(source.read_bytes(), source.name, "batprint/banners")
            migrated["banners"] += 1
        except HTTPException:
            logger.exception("legacy banner migration failed banner_id=%s", banner.id)

    for preview in db.query(models.BookPreviewPage).all():
        source = local_upload_path(preview.preview_url)
        if not source:
            continue
        if not source.is_file():
            unavailable.append({"type": "preview", "id": preview.id})
            continue
        try:
            preview.preview_url = upload_image_to_cloudinary(source.read_bytes(), source.name, "batprint/book-previews")
            migrated["previews"] += 1
        except HTTPException:
            logger.exception("legacy preview migration failed preview_id=%s", preview.id)

    db.commit()
    return {"migrated": migrated, "unavailable": unavailable, "source_files_retained": True}


@app.post("/admin/book-options")
def create_book_option(
    payload: schemas.BookOptionCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_admin(current_user)

    book = db.query(models.Book).filter(models.Book.id == payload.book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    option = models.BookOption(
        book_id=payload.book_id,
        mode=(payload.mode or "").strip(),
        print_type=normalize_print_type(payload.print_type),
        price=payload.price,
        max_copies=payload.max_copies,
    )
    db.add(option)
    db.commit()
    db.refresh(option)
    logger.info("admin created book option admin_id=%s option_id=%s", current_user.id, option.id)
    return {
        "id": option.id,
        "book_id": option.book_id,
        "mode": option.mode,
        "print_type": option.print_type,
        "price": option.price,
        "max_copies": option.max_copies,
    }


@app.put("/admin/book-options/{option_id}")
def update_book_option_admin(
    option_id: int,
    payload: schemas.BookOptionUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_admin(current_user)

    option = db.query(models.BookOption).filter(models.BookOption.id == option_id).first()
    if not option:
        raise HTTPException(status_code=404, detail="Book option not found")

    if payload.mode is not None:
        option.mode = payload.mode.strip()
    if payload.print_type is not None:
        option.print_type = normalize_print_type(payload.print_type)
    if payload.price is not None:
        if payload.price <= 0:
            raise HTTPException(status_code=400, detail="Enter a valid customer price.")
        option.price = payload.price
    if payload.max_copies is not None:
        option.max_copies = payload.max_copies

    db.commit()
    db.refresh(option)
    logger.info("admin updated book option admin_id=%s option_id=%s", current_user.id, option.id)
    return {
        "id": option.id,
        "book_id": option.book_id,
        "mode": option.mode,
        "print_type": option.print_type,
        "price": option.price,
        "max_copies": option.max_copies,
    }


@app.delete("/admin/book-options/{option_id}")
def delete_book_option_admin(
    option_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_admin(current_user)

    option = db.query(models.BookOption).filter(models.BookOption.id == option_id).first()
    if not option:
        raise HTTPException(status_code=404, detail="Book option not found")

    db.delete(option)
    db.commit()
    logger.info("admin deleted book option admin_id=%s option_id=%s", current_user.id, option_id)
    return {"message": "Book option deleted"}


@app.get("/pricing/pdf")
def get_pdf_quote(
    total_pages: int,
    copies: int = 1,
    mode: str | None = None,
    print_type: str | None = None,
    db: Session = Depends(get_db),
):
    if total_pages <= 0 or copies <= 0:
        raise HTTPException(status_code=400, detail="Pages and copies must be positive")

    pricing = get_pdf_pricing_values(print_type, db)
    total_price = calculate_pdf_total(total_pages, print_type, db)
    return {
        "mode": None,
        "print_type": pricing["print_type"],
        "price_per_page": pricing["price_per_page"],
        "base_charge": pricing["base_charge"],
        "total_pages": total_pages,
        "copies": 1,
        "total_price": total_price,
    }


@app.post("/api/uploads/pdf")
@app.post("/upload-pdf")
async def upload_pdf(
    file: UploadFile = File(...),
    total_pages: int = Form(...),
    mode: str | None = Form(None),
    print_type: str | None = Form(None),
    copies: int | None = Form(None),
    quantity: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    copies = 1
    if total_pages <= 0 or copies <= 0:
        raise HTTPException(status_code=400, detail="Pages and copies must be positive")
    normalized_print_type = validate_print_type_or_raise(print_type or "single")
    if file.content_type != "application/pdf" and not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed")

    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="PDF must be smaller than 10 MB")

    extension = Path(file.filename or "document.pdf").suffix or ".pdf"
    stored_filename = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_filename
    with destination.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    total_price = calculate_pdf_total(total_pages, normalized_print_type, db)
    vendor_total_cost = calculate_pdf_vendor_total(total_pages, normalized_print_type, db)
    upload = models.Upload(
        user_id=current_user.id,
        file_path=f"app/uploads/{stored_filename}",
        stored_filename=stored_filename,
        original_filename=file.filename,
        total_pages=total_pages,
        mode=None,
        print_type=normalized_print_type,
        copies=copies,
        calculated_price=total_price,
        vendor_total_cost=vendor_total_cost,
        profit=calculate_profit(total_price, vendor_total_cost),
    )
    db.add(upload)
    db.commit()
    db.refresh(upload)
    return serialize_upload(upload)


@app.get("/cart")
def get_cart(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    items = (
        db.query(models.CartItem)
        .options(joinedload(models.CartItem.upload), joinedload(models.CartItem.book))
        .filter(models.CartItem.user_id == current_user.id)
        .all()
    )
    serialized = [serialize_cart_item(item) for item in items]
    book_total = sum(item["total_price"] for item in serialized)
    delivery_total = sum(item["delivery_total_charge"] for item in serialized)
    return {"items": serialized, "book_total": book_total, "delivery_upgrade_total": delivery_total, "total_amount": book_total + delivery_total}


@app.get("/cart/")
def get_cart_slash(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return get_cart(db=db, current_user=current_user)


@app.post("/cart/coupon/apply")
def apply_cart_coupon(
    payload: schemas.CouponApply,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    items = (
        db.query(models.CartItem)
        .filter(models.CartItem.user_id == current_user.id)
        .all()
    )
    if not items:
        raise HTTPException(status_code=400, detail="Cart is empty")

    subtotal = sum((item.total_price or item.calculated_price or 0) for item in items)
    delivery_total = sum((item.delivery_total_charge or 0) for item in items)
    result = validate_coupon_for_user(db, payload.code, current_user.id, subtotal)
    return {
        "message": "Coupon Applied Successfully",
        "code": result["code"],
        "subtotal": result["subtotal"],
        "discount": result["discount"],
        "delivery_upgrade_total": delivery_total,
        "final_total": round(result["final_total"] + delivery_total, 2),
        "savings": result["savings"],
    }


@app.post("/cart/items")
def add_to_cart(
    payload: schemas.CartItemCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    item_type = payload.item_type.lower()

    if item_type == "book":
        if not payload.book_id:
            raise HTTPException(status_code=400, detail="Book id is required")

        book = db.query(models.Book).filter(models.Book.id == payload.book_id).first()
        if not book:
            raise HTTPException(status_code=404, detail="Book not found")

        option = get_book_option(db, payload.book_id, payload.mode, payload.print_type)
        total_price = option.price * payload.quantity
        vendor_unit_price, vendor_total_cost = calculate_book_vendor_prices(book, option.print_type, payload.quantity, db)
        line_profit = calculate_profit(total_price, vendor_total_cost)
        leave_date = payload.leave_date.strip() if payload.leave_date else None
        leave_to_date = payload.leave_to_date.strip() if payload.leave_to_date else None
        request_reason = payload.request_reason.strip() if payload.request_reason else None
        existing = (
            db.query(models.CartItem)
            .filter(
                models.CartItem.user_id == current_user.id,
                models.CartItem.item_type == "book",
                models.CartItem.book_id == payload.book_id,
                models.CartItem.mode == normalize_book_mode(option.mode),
                models.CartItem.print_type == option.print_type,
            )
            .first()
        )
        if existing:
            existing.quantity += payload.quantity
            existing.unit_price = option.price
            existing.total_price = existing.quantity * option.price
            existing.calculated_price = existing.total_price
            existing.vendor_unit_price, existing.vendor_total_cost = calculate_book_vendor_prices(
                book,
                option.print_type,
                existing.quantity,
                db,
            )
            existing.profit = calculate_profit(existing.total_price, existing.vendor_total_cost)
            existing.leave_date = leave_date or existing.leave_date
            existing.leave_to_date = leave_to_date or existing.leave_to_date
            existing.request_reason = request_reason or existing.request_reason
            cart_item = existing
        else:
            cart_item = models.CartItem(
                user_id=current_user.id,
                item_type="book",
                reference_id=payload.book_id,
                book_id=payload.book_id,
                mode=normalize_book_mode(option.mode),
                print_type=option.print_type,
                item_name=book.name,
                quantity=payload.quantity,
                unit_price=option.price,
                total_price=total_price,
                calculated_price=total_price,
                vendor_unit_price=vendor_unit_price,
                vendor_total_cost=vendor_total_cost,
                profit=line_profit,
                leave_date=leave_date,
                leave_to_date=leave_to_date,
                request_reason=request_reason,
            )
            db.add(cart_item)
    elif item_type == "pdf":
        upload_query = db.query(models.Upload).filter(models.Upload.user_id == current_user.id)
        if payload.upload_id:
            upload_query = upload_query.filter(models.Upload.id == payload.upload_id)
        elif payload.stored_filename:
            upload_query = upload_query.filter(models.Upload.stored_filename == payload.stored_filename)
        else:
            raise HTTPException(status_code=400, detail="PDF items require upload_id or stored_filename")

        upload = upload_query.first()
        if not upload:
            raise HTTPException(status_code=404, detail="Upload not found")

        if payload.total_pages and upload.total_pages != payload.total_pages:
            upload.total_pages = payload.total_pages
        if payload.quantity:
            upload.copies = 1
            upload.calculated_price = calculate_pdf_total(upload.total_pages, upload.print_type, db)
            upload.vendor_total_cost = calculate_pdf_vendor_total(upload.total_pages, upload.print_type, db)
            upload.profit = calculate_profit(upload.calculated_price, upload.vendor_total_cost)
        if payload.print_type:
            upload.print_type = validate_print_type_or_raise(payload.print_type)
            upload.calculated_price = calculate_pdf_total(upload.total_pages, upload.print_type, db)
            upload.vendor_total_cost = calculate_pdf_vendor_total(upload.total_pages, upload.print_type, db)
            upload.profit = calculate_profit(upload.calculated_price, upload.vendor_total_cost)

        line_total = upload.calculated_price
        unit_price = line_total / max(upload.copies, 1)
        vendor_unit_price = upload.vendor_total_cost / max(upload.copies, 1) if upload.vendor_total_cost is not None else None
        existing = (
            db.query(models.CartItem)
            .filter(
                models.CartItem.user_id == current_user.id,
                models.CartItem.item_type == "pdf",
                models.CartItem.upload_id == upload.id,
            )
            .first()
        )
        if existing:
            existing.quantity = upload.copies
            existing.unit_price = unit_price
            existing.total_price = line_total
            existing.calculated_price = line_total
            existing.vendor_unit_price = vendor_unit_price
            existing.vendor_total_cost = upload.vendor_total_cost
            existing.profit = calculate_profit(line_total, upload.vendor_total_cost)
            existing.item_name = upload.original_filename or upload.stored_filename
            existing.mode = upload.mode
            existing.print_type = upload.print_type
            cart_item = existing
        else:
            cart_item = models.CartItem(
                user_id=current_user.id,
                item_type="pdf",
                reference_id=upload.id,
                upload_id=upload.id,
                mode=upload.mode,
                print_type=upload.print_type,
                item_name=upload.original_filename or upload.stored_filename,
                quantity=upload.copies,
                unit_price=unit_price,
                total_price=line_total,
                calculated_price=line_total,
                vendor_unit_price=vendor_unit_price,
                vendor_total_cost=upload.vendor_total_cost,
                profit=calculate_profit(line_total, upload.vendor_total_cost),
            )
            db.add(cart_item)
    else:
        raise HTTPException(status_code=400, detail="Unsupported cart item type")

    db.commit()
    db.refresh(cart_item)
    return serialize_cart_item(cart_item)


@app.post("/cart/items/")
def add_to_cart_slash(
    payload: schemas.CartItemCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return add_to_cart(payload=payload, db=db, current_user=current_user)


@app.delete("/cart/items/{item_id}")
def remove_cart_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    item = (
        db.query(models.CartItem)
        .filter(models.CartItem.id == item_id, models.CartItem.user_id == current_user.id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    db.delete(item)
    db.commit()
    return {"message": "Cart item removed"}


@app.delete("/cart/items/{item_id}/")
def remove_cart_item_slash(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return remove_cart_item(item_id=item_id, db=db, current_user=current_user)


@app.patch("/cart/items/{item_id}")
def update_cart_item(
    item_id: int,
    payload: schemas.CartItemUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    item = (
        db.query(models.CartItem)
        .options(joinedload(models.CartItem.upload), joinedload(models.CartItem.book))
        .filter(models.CartItem.id == item_id, models.CartItem.user_id == current_user.id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    if payload.delivery_speed is not None:
        snapshot = delivery_snapshot(db, payload.delivery_speed, payload.quantity or item.quantity)
        item.delivery_speed = snapshot["speed"]
        item.delivery_price_per_book = snapshot["price_per_book"]
        item.delivery_estimated = snapshot["estimated"]
        item.delivery_total_charge = snapshot["total_charge"]

    if payload.quantity is None:
        db.commit()
        db.refresh(item)
        return serialize_cart_item(item)

    item.quantity = payload.quantity

    if item.item_type == "book":
        item.total_price = payload.quantity * item.unit_price
        item.calculated_price = item.total_price
        item.vendor_total_cost = payload.quantity * item.vendor_unit_price if item.vendor_unit_price is not None else None
        item.profit = calculate_profit(item.total_price, item.vendor_total_cost)
    elif item.item_type == "pdf":
        item.total_price = payload.quantity * item.unit_price
        item.calculated_price = item.total_price
        item.vendor_total_cost = payload.quantity * item.vendor_unit_price if item.vendor_unit_price is not None else None
        item.profit = calculate_profit(item.total_price, item.vendor_total_cost)
        if item.upload:
            item.upload.copies = payload.quantity
            item.upload.calculated_price = item.total_price
            item.upload.vendor_total_cost = item.vendor_total_cost
            item.upload.profit = item.profit
    else:
        raise HTTPException(status_code=400, detail="Unsupported cart item type")

    item.delivery_total_charge = round((item.delivery_price_per_book or 0) * payload.quantity, 2)

    db.commit()
    db.refresh(item)
    return serialize_cart_item(item)


@app.patch("/cart/items/{item_id}/")
def update_cart_item_slash(
    item_id: int,
    payload: schemas.CartItemUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return update_cart_item(item_id=item_id, payload=payload, db=db, current_user=current_user)


@app.post("/orders")
def create_order(
    order: schemas.OrderCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    request_key = normalize_idempotency_key(idempotency_key)
    effective_key = request_key

    try:
        cart_items = (
            db.query(models.CartItem)
            .options(joinedload(models.CartItem.upload), joinedload(models.CartItem.book))
            .filter(models.CartItem.user_id == current_user.id)
            .all()
        )
        if not cart_items:
            raise HTTPException(status_code=400, detail="Cart is empty")

        effective_key = request_key or build_cart_order_idempotency_key(current_user.id, order, cart_items)
        existing_order = get_idempotent_order(db, effective_key, current_user.id)
        if existing_order:
            return order_payment_response(existing_order, db)

        subtotal_amount = sum((item.total_price or item.calculated_price or 0) for item in cart_items)
        delivery_upgrade_total = 0.0
        for item in cart_items:
            snapshot = delivery_snapshot(db, item.delivery_speed or "standard", item.quantity)
            item.delivery_speed = snapshot["speed"]
            item.delivery_price_per_book = snapshot["price_per_book"]
            item.delivery_estimated = snapshot["estimated"]
            item.delivery_total_charge = snapshot["total_charge"]
            delivery_upgrade_total += snapshot["total_charge"]
        delivery_upgrade_total = round(delivery_upgrade_total, 2)
        vendor_total_cost = sum_nullable(item.vendor_total_cost for item in cart_items)
        coupon_result = None
        coupon_discount = 0.0
        total_amount = subtotal_amount
        if order.coupon_code:
            coupon_result = validate_coupon_for_user(
                db,
                order.coupon_code,
                current_user.id,
                subtotal_amount,
                lock_for_update=True,
            )
            coupon_discount = coupon_result["discount"]
            total_amount = coupon_result["final_total"]
        total_amount = round(total_amount + delivery_upgrade_total, 2)
        # Referral wallet: validated against the real ledger balance. Nothing is reserved yet - the money is held
        # when payment details are submitted, and only spent once an admin approves the payment.
        wallet_amount_paise = 0
        if order.wallet_amount:
            wallet_amount_paise = compute_wallet_application(
                db, current_user.id, total_amount, order.wallet_amount, get_referral_config(db)
            )
            total_amount = round(total_amount - paise_to_rupees(wallet_amount_paise), 2)
        wallet_only = wallet_amount_paise > 0 and rupees_to_paise(total_amount) == 0
        order_profit = calculate_order_profit(total_amount, vendor_total_cost)

        new_order = models.Order(
            user_id=current_user.id,
            user_name=order.user_name or current_user.username,
            phone_number=order.contact_number,
            hostel=order.hostel_name if order.delivery_type == "hostel" else "Day Scholar",
            delivery_type=order.delivery_type,
            hostel_name=order.hostel_name,
            contact_number=order.contact_number,
            alternate_contact_number=order.alternate_contact_number,
            subtotal_amount=subtotal_amount,
            coupon_code=coupon_result["code"] if coupon_result else None,
            coupon_discount=coupon_discount,
            delivery_upgrade_total=delivery_upgrade_total,
            priority_fulfilment_status="pending" if delivery_upgrade_total > 0 else None,
            vendor_total_cost=vendor_total_cost,
            profit=order_profit,
            amount=total_amount,
            total_amount=total_amount,
            wallet_amount_paise=wallet_amount_paise,
            payment_status="pending_verification",
            payment_method="WALLET" if wallet_only else "UPI",
            status="pending_verification",
            idempotency_key=effective_key,
        )
        db.add(new_order)
        db.flush()

        if coupon_result:
            apply_coupon_to_order(db, coupon_result, current_user.id, new_order.id)

        for cart_item in cart_items:
            upload = cart_item.upload
            item_customer_gross = cart_item.total_price or cart_item.calculated_price or 0
            item_customer_net = allocated_customer_item_total(item_customer_gross, subtotal_amount, total_amount)
            item_vendor_total = cart_item.vendor_total_cost
            db.add(
                models.OrderItem(
                    order_id=new_order.id,
                    item_type=cart_item.item_type,
                    reference_id=cart_item.reference_id,
                    book_id=cart_item.book_id,
                    upload_id=cart_item.upload_id,
                    item_name=cart_item.item_name,
                    stored_filename=upload.stored_filename if upload else None,
                    original_filename=upload.original_filename if upload else None,
                    total_pages=upload.total_pages if upload else None,
                    mode=cart_item.mode,
                    print_type=cart_item.print_type,
                    quantity=cart_item.quantity,
                    unit_price=cart_item.unit_price,
                    calculated_price=cart_item.calculated_price,
                    total_price=cart_item.total_price or cart_item.calculated_price,
                    customer_unit_price=item_customer_net / max(cart_item.quantity, 1),
                    customer_total_price=item_customer_net,
                    vendor_unit_price=cart_item.vendor_unit_price,
                    vendor_total_cost=item_vendor_total,
                    profit=calculate_profit(item_customer_net, item_vendor_total),
                    leave_date=cart_item.leave_date,
                    leave_to_date=cart_item.leave_to_date,
                    request_reason=cart_item.request_reason,
                    delivery_speed=cart_item.delivery_speed or "standard",
                    delivery_price_per_book=cart_item.delivery_price_per_book or 0,
                    delivery_estimated=cart_item.delivery_estimated,
                    delivery_total_charge=cart_item.delivery_total_charge or 0,
                )
            )

        db.commit()
        db.refresh(new_order)
    except IntegrityError:
        db.rollback()
        existing_order = get_idempotent_order(db, effective_key, current_user.id)
        if existing_order:
            return order_payment_response(existing_order, db)
        raise HTTPException(status_code=409, detail="Duplicate order request")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("order creation failed user_id=%s", current_user.id)
        raise HTTPException(status_code=500, detail="Unable to create order")

    logger.info("order created order_id=%s user_id=%s total=%s", new_order.id, current_user.id, new_order.total_amount)
    return order_payment_response(new_order, db)


@app.post("/api/orders")
def create_api_order(
    payload: schemas.ApiOrderCreate,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if not payload.items:
        raise HTTPException(status_code=400, detail="At least one item is required")

    request_key = normalize_idempotency_key(idempotency_key)
    effective_key = request_key or make_idempotency_key("api-order", payload.model_dump())
    existing_order = get_idempotent_order(db, effective_key)
    if existing_order:
        return {"order_id": existing_order.id, "total_amount": existing_order.total_amount}

    try:
        user = db.query(models.User).filter(models.User.phone_number == payload.phone_number).first()
        if user is None:
            username = build_unique_username(payload.username, payload.phone_number, db)
            generated_password = generate_system_password()
            user = models.User(
                username=username,
                password_hash=generated_password,
                password=generated_password,
                role="user",
                phone_number=payload.phone_number,
                hostel=payload.hostel,
                alternate_phone=payload.alternate_phone,
            )
            db.add(user)
            db.flush()
        else:
            user.username = payload.username.strip() or user.username
            user.phone_number = payload.phone_number
            user.hostel = payload.hostel
            user.alternate_phone = payload.alternate_phone

        order = models.Order(
            user_id=user.id,
            user_name=payload.username,
            phone_number=payload.phone_number,
            hostel=payload.hostel,
            delivery_type="hostel",
            hostel_name=payload.hostel,
            contact_number=payload.phone_number,
            alternate_contact_number=payload.alternate_phone,
            amount=0,
            total_amount=0,
            payment_status="pending_verification",
            payment_method="UPI",
            status="pending_verification",
            idempotency_key=effective_key,
        )
        db.add(order)
        db.flush()

        total_amount = 0.0
        vendor_costs = []
        for requested_item in payload.items:
            book = (
                db.query(models.Book)
                .options(joinedload(models.Book.options))
                .filter(models.Book.id == requested_item.book_id, models.Book.is_active.is_(True))
                .first()
            )
            if not book:
                raise HTTPException(status_code=404, detail=f"Book {requested_item.book_id} not found")

            if requested_item.mode is not None or requested_item.print_type is not None:
                option = get_book_option(
                    db,
                    requested_item.book_id,
                    requested_item.mode or "",
                    requested_item.print_type or "",
                )
            else:
                option = sorted(book.options, key=lambda item: item.price)[0] if book.options else None

            if option is None:
                raise HTTPException(status_code=400, detail=f"Book {book.name} does not have pricing configured")

            line_total = option.price * requested_item.quantity
            vendor_unit_price, vendor_line_total = calculate_book_vendor_prices(
                book,
                option.print_type,
                requested_item.quantity,
                db,
            )
            total_amount += line_total
            vendor_costs.append(vendor_line_total)
            db.add(
                models.OrderItem(
                    order_id=order.id,
                    item_type="book",
                    reference_id=book.id,
                    book_id=book.id,
                    item_name=book.name,
                    mode=normalize_book_mode(option.mode),
                    print_type=option.print_type,
                    quantity=requested_item.quantity,
                    unit_price=option.price,
                    calculated_price=line_total,
                    total_price=line_total,
                    customer_unit_price=option.price,
                    customer_total_price=line_total,
                    vendor_unit_price=vendor_unit_price,
                    vendor_total_cost=vendor_line_total,
                    profit=calculate_profit(line_total, vendor_line_total),
                )
            )

        vendor_total_cost = sum_nullable(vendor_costs)
        order.amount = total_amount
        order.total_amount = total_amount
        order.subtotal_amount = total_amount
        order.vendor_total_cost = vendor_total_cost
        order.profit = calculate_order_profit(total_amount, vendor_total_cost)
        db.commit()
        db.refresh(order)
    except IntegrityError:
        db.rollback()
        existing_order = get_idempotent_order(db, effective_key)
        if existing_order:
            return {"order_id": existing_order.id, "total_amount": existing_order.total_amount}
        raise HTTPException(status_code=409, detail="Duplicate order request")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("api order creation failed")
        raise HTTPException(status_code=500, detail="Unable to create order")

    logger.info("api order created order_id=%s user_id=%s total=%s", order.id, user.id, total_amount)
    return {"order_id": order.id, "total_amount": order.total_amount}



def make_idempotency_key(namespace: str, *parts):
    payload = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{namespace}:{digest}"


def build_cart_order_idempotency_key(user_id: int, order: schemas.OrderCreate, cart_items):
    item_fingerprint = [
        {
            "id": item.id,
            "type": item.item_type,
            "book_id": item.book_id,
            "upload_id": item.upload_id,
            "mode": item.mode,
            "print_type": item.print_type,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "total_price": item.total_price or item.calculated_price,
        }
        for item in sorted(cart_items, key=lambda cart_item: cart_item.id)
    ]
    return make_idempotency_key("cart-order", user_id, order.model_dump(), item_fingerprint)


def normalize_idempotency_key(value: str | None):
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > 160:
        raise HTTPException(status_code=400, detail="Idempotency key is too long")
    return normalized


def order_payment_response(order: models.Order, db: Session):
    response = {
        "order_id": order.id,
        "total_amount": order.total_amount,
        "amount": order.amount or order.total_amount,
        "subtotal_amount": getattr(order, "subtotal_amount", None) or order.total_amount,
        "coupon_code": getattr(order, "coupon_code", None),
        "coupon_discount": getattr(order, "coupon_discount", 0) or 0,
        "wallet_amount": paise_to_rupees(getattr(order, "wallet_amount_paise", 0)),
        "wallet_only": order.payment_method == "WALLET",
        "upi_id": require_active_upi_id(db),
        "payment_status": order.payment_status,
    }
    if response["wallet_only"]:
        response["order"] = serialize_order(order)
    return response


def build_checkout_snapshot(db: Session, payload: schemas.CashfreeCheckoutStart, current_user: models.User) -> dict:
    cart_items = (
        db.query(models.CartItem)
        .options(joinedload(models.CartItem.upload), joinedload(models.CartItem.book))
        .filter(models.CartItem.user_id == current_user.id)
        .all()
    )
    if not cart_items:
        raise HTTPException(status_code=400, detail="Cart is empty")

    subtotal = round(sum((item.total_price or item.calculated_price or 0) for item in cart_items), 2)
    delivery_total = 0.0
    items = []
    for item in cart_items:
        speed = delivery_snapshot(db, item.delivery_speed or "standard", item.quantity)
        delivery_total += speed["total_charge"]
        upload = item.upload
        items.append({
            "item_type": item.item_type, "reference_id": item.reference_id, "book_id": item.book_id,
            "upload_id": item.upload_id, "item_name": item.item_name, "stored_filename": upload.stored_filename if upload else None,
            "original_filename": upload.original_filename if upload else None, "total_pages": upload.total_pages if upload else None,
            "mode": item.mode, "print_type": item.print_type, "quantity": item.quantity,
            "unit_price": item.unit_price, "total_price": item.total_price or item.calculated_price,
            "vendor_unit_price": item.vendor_unit_price, "vendor_total_cost": item.vendor_total_cost,
            "leave_date": item.leave_date, "leave_to_date": item.leave_to_date, "request_reason": item.request_reason,
            "delivery_speed": speed["speed"], "delivery_price_per_book": speed["price_per_book"],
            "delivery_estimated": speed["estimated"], "delivery_total_charge": speed["total_charge"],
        })
    coupon_discount = 0.0
    coupon_code = None
    if payload.coupon_code:
        coupon = validate_coupon_for_user(db, payload.coupon_code, current_user.id, subtotal, lock_for_update=True)
        coupon_discount, coupon_code = coupon["discount"], coupon["code"]
    pre_wallet = round(subtotal - coupon_discount + delivery_total, 2)
    wallet_paise = compute_wallet_application(db, current_user.id, pre_wallet, payload.wallet_amount, get_referral_config(db)) if payload.wallet_amount else 0
    amount = round(pre_wallet - paise_to_rupees(wallet_paise), 2)
    if amount < 1:
        raise HTTPException(status_code=400, detail="Online payment amount must be at least ₹1.")
    return {
        "customer": {"user_name": payload.user_name or current_user.username, "college_id": payload.college_id, "delivery_type": payload.delivery_type,
                     "hostel_name": payload.hostel_name, "block": payload.block, "room_number": payload.room_number,
                     "delivery_address": payload.delivery_address, "contact_number": payload.contact_number,
                     "alternate_contact_number": payload.alternate_contact_number},
        "items": items, "subtotal": subtotal, "delivery_total": round(delivery_total, 2),
        "coupon_code": coupon_code, "coupon_discount": coupon_discount, "wallet_amount_paise": wallet_paise,
        "amount": amount, "vendor_total": sum_nullable(item["vendor_total_cost"] for item in items),
    }


def cashfree_request(method: str, path: str, *, payload: dict | None = None, idempotency_key: str | None = None) -> dict:
    try:
        response = requests.request(method, f"{cashfree_base_url()}{path}", json=payload, headers=cashfree_headers(idempotency_key), timeout=20)
    except requests.RequestException:
        logger.exception("Cashfree request failed path=%s", path)
        raise HTTPException(status_code=502, detail="Unable to contact the payment service. Please try again.")
    if response.status_code >= 400:
        logger.warning("Cashfree rejected request path=%s status=%s", path, response.status_code)
        raise HTTPException(status_code=502, detail="Unable to start payment. Please try again.")
    return response.json()


def finalize_cashfree_attempt(db: Session, attempt: models.PaymentAttempt, payment_id: str | None = None) -> models.Order | None:
    if attempt.finalized_order_id:
        return db.query(models.Order).filter(models.Order.id == attempt.finalized_order_id).first()
    gateway_order = cashfree_request("GET", f"/orders/{attempt.gateway_order_id}")
    if gateway_order.get("order_status") != "PAID" or gateway_order.get("order_currency") != "INR" or round(float(gateway_order.get("order_amount", 0)), 2) != round(float(attempt.amount), 2):
        attempt.status = str(gateway_order.get("order_status", "PENDING")).lower()
        attempt.updated_at = now_utc()
        db.commit()
        return None
    snapshot = json.loads(attempt.checkout_snapshot)
    customer = snapshot["customer"]
    order = models.Order(
        user_id=attempt.user_id, user_name=customer["user_name"], college_id=customer.get("college_id"), phone_number=customer["contact_number"],
        hostel=customer["hostel_name"] if customer["delivery_type"] == "hostel" else "Day Scholar",
        delivery_type=customer["delivery_type"], hostel_name=customer["hostel_name"], block=customer.get("block"),
        room_number=customer.get("room_number"), delivery_address=customer.get("delivery_address"),
        contact_number=customer["contact_number"], alternate_contact_number=customer.get("alternate_contact_number"),
        subtotal_amount=snapshot["subtotal"], coupon_code=snapshot["coupon_code"], coupon_discount=snapshot["coupon_discount"],
        delivery_upgrade_total=snapshot["delivery_total"], priority_fulfilment_status="pending" if snapshot["delivery_total"] > 0 else None,
        vendor_total_cost=snapshot["vendor_total"], profit=calculate_order_profit(snapshot["amount"], snapshot["vendor_total"]),
        amount=snapshot["amount"], total_amount=snapshot["amount"], wallet_amount_paise=snapshot["wallet_amount_paise"],
        payment_status="paid", payment_method="CASHFREE", transaction_id=payment_id or attempt.gateway_payment_id,
        status="approved", idempotency_key=f"cashfree:{attempt.idempotency_key}", verified_at=now_utc(), verified_by="cashfree",
    )
    db.add(order); db.flush()
    if snapshot["coupon_code"]:
        coupon = validate_coupon_for_user(db, snapshot["coupon_code"], attempt.user_id, snapshot["subtotal"], lock_for_update=True)
        apply_coupon_to_order(db, coupon, attempt.user_id, order.id)
    for item in snapshot["items"]:
        db.add(models.OrderItem(order_id=order.id, **item, calculated_price=item["total_price"], customer_unit_price=item["total_price"] / max(item["quantity"], 1), customer_total_price=item["total_price"], profit=calculate_profit(item["total_price"], item["vendor_total_cost"])))
    db.query(models.CartItem).filter(models.CartItem.user_id == attempt.user_id).delete(synchronize_session=False)
    attempt.status, attempt.finalized_order_id, attempt.gateway_payment_id, attempt.paid_at, attempt.updated_at = "paid", order.id, payment_id or attempt.gateway_payment_id, now_utc(), now_utc()
    db.commit(); db.refresh(order)
    return order


def payment_submission_response(order: models.Order) -> dict:
    return {
        "success": True,
        "message": "Payment details submitted for verification.",
        "order_id": order.id,
        "order": serialize_order(order),
    }


def get_idempotent_order(db: Session, idempotency_key: str | None, user_id: int | None = None):
    if not idempotency_key:
        return None
    query = db.query(models.Order).filter(models.Order.idempotency_key == idempotency_key)
    if user_id is not None:
        query = query.filter(models.Order.user_id == user_id)
    return query.first()


@app.post("/payment/cashfree/session")
def create_cashfree_payment_session(
    payload: schemas.CashfreeCheckoutStart,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    require_cashfree_configuration()
    key = normalize_idempotency_key(idempotency_key) or str(uuid.uuid4())
    attempt = db.query(models.PaymentAttempt).filter(models.PaymentAttempt.idempotency_key == key, models.PaymentAttempt.user_id == current_user.id).first()
    if attempt:
        if attempt.status == "paid":
            return {"status": "PAID", "order_id": attempt.finalized_order_id}
        return {"payment_session_id": attempt.payment_session_id, "order_id": attempt.gateway_order_id, "environment": CF_ENVIRONMENT, "amount": attempt.amount}
    snapshot = build_checkout_snapshot(db, payload, current_user)
    gateway_order_id = f"bp_cf_{uuid.uuid4().hex[:28]}"
    response = cashfree_request("POST", "/orders", payload={
        "order_id": gateway_order_id, "order_amount": snapshot["amount"], "order_currency": "INR",
        "customer_details": {"customer_id": f"user_{current_user.id}", "customer_name": snapshot["customer"]["user_name"], "customer_phone": snapshot["customer"]["contact_number"]},
        "order_meta": {"return_url": f"{CF_FRONTEND_RETURN_URL}?cashfree_order_id={gateway_order_id}", "notify_url": CF_WEBHOOK_URL},
        "order_note": "BatPrint online payment",
    }, idempotency_key=str(uuid.uuid4()))
    session_id = response.get("payment_session_id")
    if not session_id:
        raise HTTPException(status_code=502, detail="The payment service did not return a checkout session.")
    attempt = models.PaymentAttempt(user_id=current_user.id, idempotency_key=key, gateway_order_id=gateway_order_id, payment_session_id=session_id, amount=snapshot["amount"], currency="INR", status="active", checkout_snapshot=json.dumps(snapshot))
    db.add(attempt); db.commit()
    return {"payment_session_id": session_id, "order_id": gateway_order_id, "environment": CF_ENVIRONMENT, "amount": snapshot["amount"]}


@app.post("/payment/cashfree/verify/{gateway_order_id}")
def verify_cashfree_payment(
    gateway_order_id: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    attempt = db.query(models.PaymentAttempt).filter(models.PaymentAttempt.gateway_order_id == gateway_order_id, models.PaymentAttempt.user_id == current_user.id).first()
    if not attempt:
        raise HTTPException(status_code=404, detail="Payment attempt not found.")
    order = finalize_cashfree_attempt(db, attempt)
    if not order:
        status = (attempt.status or "pending").upper()
        if status in {"FAILED", "CANCELLED", "EXPIRED", "TERMINATED"}:
            return {"status": "FAILED", "message": "Payment was not completed. No order was created."}
        return {"status": "PENDING", "message": "Payment is still being confirmed. Please check again shortly."}
    return {"status": "PAID", "order": serialize_order(order)}


@app.post("/payment/cashfree/webhook")
async def cashfree_webhook(request: Request, db: Session = Depends(get_db)):
    raw_body = await request.body()
    signature = request.headers.get("x-webhook-signature", "")
    timestamp = request.headers.get("x-webhook-timestamp", "")
    expected = base64.b64encode(hmac.new(CF_CLIENT_SECRET.encode(), timestamp.encode() + raw_body, hashlib.sha256).digest()).decode()
    if not CF_CLIENT_SECRET or not signature or not timestamp or not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        payload = json.loads(raw_body)
        data = payload.get("data", {})
        order_data = data.get("order", {})
        payment_data = data.get("payment", {})
        gateway_order_id = order_data.get("order_id")
        payment_id = str(payment_data.get("cf_payment_id") or "") or None
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    attempt = db.query(models.PaymentAttempt).filter(models.PaymentAttempt.gateway_order_id == gateway_order_id).first()
    if not attempt:
        return {"received": True}
    event_id = request.headers.get("x-webhook-event-id") or f"{gateway_order_id}:{payment_id or hashlib.sha256(raw_body).hexdigest()}"
    if attempt.processed_event_id == event_id:
        return {"received": True, "duplicate": True}
    attempt.processed_event_id = event_id
    if payment_data.get("payment_status") == "SUCCESS":
        finalize_cashfree_attempt(db, attempt, payment_id)
    else:
        attempt.status = str(payment_data.get("payment_status", "PENDING")).lower(); attempt.updated_at = now_utc(); db.commit()
    return {"received": True}

DUPLICATE_UTR_MESSAGE = "This UTR has already been submitted."
DUPLICATE_TRANSACTION_MESSAGE = "This transaction ID has already been submitted."
PAYMENT_ALREADY_VERIFIED_MESSAGE = "This payment has already been verified."
CUSTOMER_REJECTED_MESSAGE = (
    "We couldn't verify this payment. If you believe this is a mistake, "
    "please contact support with your order number and UTR."
)


def append_verification_note(order: models.Order, note: str):
    """Add an internal review note without ever overwriting earlier ones."""
    current = (order.verification_notes or "").strip()
    if note in current:
        return
    order.verification_notes = f"{current} | {note}" if current else note


def _find_duplicate_payment_reference(db: Session, order_id: int, utr_number: str, transaction_id: str | None):
    """Return ("utr" | "transaction_id", existing_order) when another order already used the reference."""
    normalized_utr = utr_number.strip().lower()
    duplicate_utr = (
        db.query(models.Order)
        .filter(
            models.Order.id != order_id,
            or_(
                func.lower(models.Order.utr) == normalized_utr,
                func.lower(models.Order.utr_number) == normalized_utr,
            ),
        )
        .first()
    )
    if duplicate_utr:
        return "utr", duplicate_utr

    normalized_transaction_id = (transaction_id or "").strip().lower()
    if normalized_transaction_id:
        duplicate_transaction = (
            db.query(models.Order)
            .filter(
                models.Order.id != order_id,
                func.lower(models.Order.transaction_id) == normalized_transaction_id,
            )
            .first()
        )
        if duplicate_transaction:
            return "transaction_id", duplicate_transaction

    return None


def _mark_duplicate_payment_attempt(db: Session, order: models.Order, kind: str, existing_order: models.Order):
    """Reject a re-used reference with a customer-safe message and flag both orders for admin review.

    The wording is deliberately neutral: a repeated reference is a reason to look closer, not proof of fraud.
    Nothing is stored on the attempting order, so the original record keeps the reference.
    """
    label = "UTR" if kind == "utr" else "transaction ID"
    order.fraud_flag = True
    append_verification_note(order, f"Flagged for review: a submission reused a {label} already recorded on order BP{existing_order.id}")
    existing_order.fraud_flag = True
    append_verification_note(existing_order, f"Flagged for review: order BP{order.id} tried to reuse this {label}")
    db.commit()
    raise HTTPException(
        status_code=409,
        detail=DUPLICATE_UTR_MESSAGE if kind == "utr" else DUPLICATE_TRANSACTION_MESSAGE,
    )


def _ensure_order_accepts_payment_details(order: models.Order):
    """Payment details can only be added while the order still awaits a verification decision."""
    if order.status == "pending_verification":
        return
    if order.status == "rejected":
        raise HTTPException(
            status_code=409,
            detail="This payment was not accepted, so new payment details can't be added to this order. Please contact support.",
        )
    raise HTTPException(status_code=409, detail=PAYMENT_ALREADY_VERIFIED_MESSAGE)


def _apply_payment_reference(order: models.Order, utr_number: str, transaction_id: str, verification_key: str | None):
    previous_reference = (order.utr_number or order.utr or "").strip()
    order.utr = utr_number
    order.utr_number = utr_number
    order.transaction_id = transaction_id
    order.payment_verification_key = verification_key
    order.payment_status = "pending_verification"
    order.status = "pending_verification"
    # The first submission time is the evidence; a corrected reference never rewrites it.
    if order.payment_submitted_at is None:
        order.payment_submitted_at = now_utc()
    if previous_reference and previous_reference.lower() != utr_number.lower():
        append_verification_note(order, "Customer corrected the payment reference before verification")
    append_verification_note(order, "Awaiting manual admin verification")


@app.post("/api/orders/verify")
def verify_api_order(
    payload: schemas.ApiOrderVerify,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    utr_number = payload.utr_number.strip()
    transaction_id = payload.transaction_id.strip()
    verification_key = normalize_idempotency_key(idempotency_key) or make_idempotency_key(
        "api-payment-verify",
        payload.model_dump(),
    )

    try:
        order = db.query(models.Order).filter(models.Order.id == payload.order_id).first()
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        same_reference = (
            (order.utr_number or order.utr or "").strip().lower() == utr_number.lower()
            and (order.transaction_id or "").strip().lower() == transaction_id.lower()
        )
        if same_reference or (verification_key and order.payment_verification_key == verification_key):
            return {"message": "Order verified", "order_id": order.id, "success": True}

        _ensure_order_accepts_payment_details(order)

        duplicate = _find_duplicate_payment_reference(db, order.id, utr_number, transaction_id)
        if duplicate:
            _mark_duplicate_payment_attempt(db, order, *duplicate)

        _apply_payment_reference(order, utr_number, transaction_id, verification_key)
        order.payment_method = "UPI"
        db.query(models.CartItem).filter(models.CartItem.user_id == order.user_id).delete()
        db.commit()
    except IntegrityError:
        # Lost a race against another submission: the database unique index stopped the second one.
        db.rollback()
        order = db.query(models.Order).filter(models.Order.id == payload.order_id).first()
        if order and verification_key and order.payment_verification_key == verification_key:
            return {"message": "Order verified", "order_id": order.id, "success": True}
        duplicate = _find_duplicate_payment_reference(db, payload.order_id, utr_number, transaction_id)
        if order and duplicate:
            _mark_duplicate_payment_attempt(db, order, *duplicate)
        raise HTTPException(status_code=409, detail="Duplicate payment verification")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("api payment verification failed order_id=%s", payload.order_id)
        raise HTTPException(status_code=500, detail="Unable to verify payment")

    logger.info("api order verified order_id=%s", order.id)
    return {"message": "Order verified", "order_id": order.id, "success": True}


@app.post("/order/create")
def create_manual_payment_order(
    order: schemas.ManualOrderCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    request_key = normalize_idempotency_key(idempotency_key)
    effective_key = request_key or make_idempotency_key("manual-order", current_user.id, order.model_dump())
    existing_order = get_idempotent_order(db, effective_key, current_user.id)
    if existing_order:
        return order_payment_response(existing_order, db)

    try:
        new_order = models.Order(
            user_id=current_user.id,
            user_name=order.user_name,
            phone_number=order.phone_number,
            hostel=order.hostel if order.delivery_type == "hostel" else "Day Scholar",
            delivery_type=order.delivery_type,
            hostel_name=order.hostel if order.delivery_type == "hostel" else None,
            contact_number=order.phone_number,
            alternate_contact_number=order.alternate_number or order.alternate_phone,
            amount=order.amount,
            total_amount=order.amount,
            payment_status="pending_verification",
            payment_method="UPI",
            status="pending_verification",
            idempotency_key=effective_key,
        )
        db.add(new_order)
        db.commit()
        db.refresh(new_order)
    except IntegrityError:
        db.rollback()
        existing_order = get_idempotent_order(db, effective_key, current_user.id)
        if existing_order:
            return order_payment_response(existing_order, db)
        raise HTTPException(status_code=409, detail="Duplicate order request")
    except Exception:
        db.rollback()
        logger.exception("manual payment order creation failed user_id=%s", current_user.id)
        raise HTTPException(status_code=500, detail="Unable to create order")

    logger.info("manual payment order created order_id=%s user_id=%s total=%s", new_order.id, current_user.id, new_order.total_amount)
    return order_payment_response(new_order, db)


@app.post("/payment/submit-verification")
def submit_payment_verification(
    payload: schemas.PaymentVerificationCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    utr_number = payload.utr_number.strip()
    transaction_id = (payload.transaction_id or "").strip()
    verification_key = normalize_idempotency_key(idempotency_key) or make_idempotency_key(
        "payment-verify",
        current_user.id,
        payload.model_dump(),
    )

    try:
        order = (
            db.query(models.Order)
            .filter(models.Order.id == payload.order_id, models.Order.user_id == current_user.id)
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        same_reference = (
            (order.utr_number or order.utr or "").strip().lower() == utr_number.lower()
            and (order.transaction_id or "").strip().lower() == transaction_id.lower()
        )
        if same_reference or (verification_key and order.payment_verification_key == verification_key):
            return payment_submission_response(order)

        _ensure_order_accepts_payment_details(order)

        duplicate = _find_duplicate_payment_reference(db, order.id, utr_number, transaction_id)
        if duplicate:
            _mark_duplicate_payment_attempt(db, order, *duplicate)

        _apply_payment_reference(order, utr_number, transaction_id, verification_key)
        place_wallet_hold(db, order)
        db.query(models.CartItem).filter(models.CartItem.user_id == order.user_id).delete()
        db.commit()
    except IntegrityError:
        # Lost a race against another submission: the database unique index stopped the second one.
        db.rollback()
        order = (
            db.query(models.Order)
            .filter(models.Order.id == payload.order_id, models.Order.user_id == current_user.id)
            .first()
        )
        if order and verification_key and order.payment_verification_key == verification_key:
            return payment_submission_response(order)
        duplicate = _find_duplicate_payment_reference(db, payload.order_id, utr_number, transaction_id)
        if order and duplicate:
            _mark_duplicate_payment_attempt(db, order, *duplicate)
        raise HTTPException(status_code=409, detail="Duplicate payment verification")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("payment verification failed order_id=%s user_id=%s", payload.order_id, current_user.id)
        raise HTTPException(status_code=500, detail="Unable to submit payment verification")

    logger.info("payment verification submitted order_id=%s", order.id)
    return payment_submission_response(order)

@app.get("/my-orders")
def my_orders(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    orders = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.items).joinedload(models.OrderItem.upload),
        )
        .filter(models.Order.user_id == current_user.id)
        .order_by(models.Order.created_at.desc())
        .all()
    )
    return [serialize_order(order) for order in orders]


def serialize_feedback(feedback: models.OrderFeedback) -> dict:
    return {
        "id": feedback.id, "order_id": feedback.order_id, "rating": feedback.rating,
        "category": feedback.category, "comment": feedback.comment, "status": feedback.status,
        "created_at": iso_utc(feedback.created_at), "updated_at": iso_utc(feedback.updated_at),
    }


def serialize_general_feedback(feedback: models.GeneralFeedback) -> dict:
    return {
        "id": feedback.id, "order_id": None, "rating": feedback.rating,
        "category": feedback.category, "comment": feedback.comment, "status": feedback.status,
        "created_at": iso_utc(feedback.created_at), "updated_at": iso_utc(feedback.updated_at),
        "source": "general",
    }


@app.get("/orders/{order_id}/feedback")
def get_my_order_feedback(order_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    feedback = (db.query(models.OrderFeedback)
                .filter(models.OrderFeedback.order_id == order_id, models.OrderFeedback.user_id == current_user.id).first())
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")
    return serialize_feedback(feedback)


@app.post("/orders/{order_id}/feedback")
def submit_order_feedback(
    order_id: int, payload: schemas.FeedbackCreate, db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    order = db.query(models.Order).filter(models.Order.id == order_id, models.Order.user_id == current_user.id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "rejected" or order.payment_status == "rejected":
        raise HTTPException(status_code=409, detail="Feedback is unavailable for a rejected order.")
    if db.query(models.OrderFeedback.id).filter(models.OrderFeedback.order_id == order_id).first():
        raise HTTPException(status_code=409, detail="Feedback has already been submitted for this order.")
    feedback = models.OrderFeedback(order_id=order_id, user_id=current_user.id, rating=payload.rating, category=payload.category, comment=payload.comment)
    db.add(feedback)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Feedback has already been submitted for this order.")
    except SQLAlchemyError:
        db.rollback()
        logger.exception("feedback submission failed order_id=%s user_id=%s", order_id, current_user.id)
        raise HTTPException(status_code=500, detail="Unable to save feedback. Please try again.")
    db.refresh(feedback)
    return serialize_feedback(feedback)


@app.post("/feedback")
def submit_general_feedback(
    payload: schemas.FeedbackCreate, db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    feedback = models.GeneralFeedback(
        user_id=current_user.id, rating=payload.rating,
        category=payload.category, comment=payload.comment,
    )
    db.add(feedback)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("general feedback submission failed user_id=%s", current_user.id)
        raise HTTPException(status_code=500, detail="Unable to save feedback. Please try again.")
    db.refresh(feedback)
    return serialize_general_feedback(feedback)


@app.get("/admin/feedback")
def admin_feedback(
    rating: int | None = Query(None, ge=1, le=5), category: str | None = Query(None),
    status: str | None = Query(None), date_from: date_type | None = Query(None), date_to: date_type | None = Query(None),
    newest: bool = Query(True), db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    query = db.query(models.OrderFeedback).options(joinedload(models.OrderFeedback.user))
    if rating: query = query.filter(models.OrderFeedback.rating == rating)
    if category: query = query.filter(models.OrderFeedback.category == category)
    if status: query = query.filter(models.OrderFeedback.status == status)
    if date_from: query = query.filter(models.OrderFeedback.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to: query = query.filter(models.OrderFeedback.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    order_feedback = query.all()
    general_query = db.query(models.GeneralFeedback).options(joinedload(models.GeneralFeedback.user))
    if rating: general_query = general_query.filter(models.GeneralFeedback.rating == rating)
    if category: general_query = general_query.filter(models.GeneralFeedback.category == category)
    if status: general_query = general_query.filter(models.GeneralFeedback.status == status)
    if date_from: general_query = general_query.filter(models.GeneralFeedback.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to: general_query = general_query.filter(models.GeneralFeedback.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    general_feedback = general_query.all()
    items = [
        {**serialize_feedback(item), "username": item.user.username if item.user else "", "order_ref": f"BP{item.order_id}", "source": "order"}
        for item in order_feedback
    ] + [
        {**serialize_general_feedback(item), "username": item.user.username if item.user else "", "order_ref": "General"}
        for item in general_feedback
    ]
    items.sort(key=lambda item: item["created_at"] or "", reverse=newest)
    distribution = {
        str(star): (
            db.query(models.OrderFeedback).filter(models.OrderFeedback.rating == star).count()
            + db.query(models.GeneralFeedback).filter(models.GeneralFeedback.rating == star).count()
        )
        for star in range(1, 6)
    }
    total = sum(distribution.values())
    average = (sum(star * count for star, count in ((int(key), value) for key, value in distribution.items())) / total) if total else 0
    return {"items": items, "summary": {"total": total, "average": round(average, 1), "distribution": distribution}}


@app.patch("/admin/feedback/{feedback_id}")
def update_admin_feedback_status(feedback_id: int, payload: schemas.FeedbackStatusUpdate, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_admin_user)):
    feedback = db.query(models.OrderFeedback).filter(models.OrderFeedback.id == feedback_id).first()
    if not feedback: raise HTTPException(status_code=404, detail="Feedback not found")
    feedback.status = payload.status
    feedback.updated_at = now_utc()
    db.commit()
    return serialize_feedback(feedback)


def priority_delivery_orders_query(db: Session, speed: str | None = None, fulfilment_status: str | None = None):
    query = (
        db.query(models.Order)
        .options(joinedload(models.Order.items), joinedload(models.Order.user))
        .filter(models.Order.payment_status.in_(PAYMENT_APPROVED_STATUSES))
        .filter(models.Order.delivery_upgrade_total > 0)
    )
    if fulfilment_status:
        query = query.filter(models.Order.priority_fulfilment_status == fulfilment_status)
    orders = query.order_by(models.Order.created_at.desc()).all()
    if speed in {"faster", "fastest"}:
        orders = [order for order in orders if any(item.delivery_speed == speed for item in order.items)]
    return orders


def serialize_priority_order(order: models.Order) -> dict:
    priority_items = [item for item in order.items if item.delivery_speed in {"faster", "fastest"}]
    return {
        **serialize_order(order, include_user=True),
        "priority_book_count": len(priority_items),
        "priority_speeds": sorted({item.delivery_speed for item in priority_items}),
    }


def serialize_manager_priority_order(order: models.Order) -> dict:
    priority_items = [item for item in order.items if item.delivery_speed in {"faster", "fastest"}]
    payload = serialize_delivery_order(order)
    payload.update({
        "priority_book_count": len(priority_items),
        "priority_speeds": sorted({item.delivery_speed for item in priority_items}),
    })
    return payload


@app.get("/admin/faster-delivery/orders")
def admin_priority_delivery_orders(
    speed: str | None = Query(None), fulfilment_status: str | None = Query(None),
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_admin_user),
):
    return [serialize_priority_order(order) for order in priority_delivery_orders_query(db, speed, fulfilment_status)]


@app.get("/accountant/faster-delivery/orders")
@app.get("/manager/faster-delivery/orders")
def accountant_priority_delivery_orders(
    speed: str | None = Query(None), fulfilment_status: str | None = Query(None),
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user),
):
    orders = priority_delivery_orders_query(db, speed, fulfilment_status)
    if current_user.role == "manager":
        orders = [order for order in orders if order.status != "delivered"]
    return [serialize_manager_priority_order(order) for order in orders]


@app.patch("/admin/faster-delivery/orders/{order_id}")
@app.patch("/accountant/faster-delivery/orders/{order_id}")
@app.patch("/manager/faster-delivery/orders/{order_id}")
def update_priority_delivery_status(
    order_id: int, payload: schemas.PriorityFulfilmentUpdate,
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user),
):
    allowed = {"pending", "processing", "ready_for_dispatch", "dispatched", "delivered"}
    if payload.status not in allowed:
        raise HTTPException(status_code=422, detail="Invalid priority fulfilment status.")
    query = db.query(models.Order).filter(models.Order.id == order_id, models.Order.delivery_upgrade_total > 0)
    if current_user.role == "manager":
        query = query.filter(models.Order.status != "delivered")
    order = query.first()
    if not order:
        raise HTTPException(status_code=404, detail="Priority delivery order not found")
    order.priority_fulfilment_status = payload.status
    db.add(models.PaymentDecisionEvent(
        order_id=order.id, actor_id=current_user.id, actor_username=current_user.username,
        actor_role=current_user.role, event="priority_delivery", previous_status=None,
        new_status=payload.status, notes=payload.note,
    ))
    db.commit()
    return {"message": "Priority delivery status updated", "status": order.priority_fulfilment_status}


@app.get("/support-threads")
def my_support_threads(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    threads = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages))
        .filter(models.SupportThread.user_id == current_user.id)
        .order_by(models.SupportThread.updated_at.desc())
        .all()
    )
    return [serialize_support_thread(thread) for thread in threads]


@app.post("/support-threads")
def create_support_thread(
    payload: schemas.SupportMessageCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    thread = models.SupportThread(
        user_id=current_user.id,
        status="open",
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.flush()
    db.add(
        models.SupportMessage(
            thread_id=thread.id,
            user_id=current_user.id,
            sender_role="user",
            message=payload.message.strip(),
            created_at=now,
        )
    )
    db.commit()
    db.refresh(thread)
    logger.info("support thread created user_id=%s thread_id=%s", current_user.id, thread.id)
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages))
        .filter(models.SupportThread.id == thread.id)
        .first()
    )
    return serialize_support_thread(thread)


@app.post("/support-threads/{thread_id}/messages")
def add_support_message(
    thread_id: int,
    payload: schemas.SupportMessageCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages))
        .filter(models.SupportThread.id == thread_id, models.SupportThread.user_id == current_user.id)
        .first()
    )
    if not thread:
        raise HTTPException(status_code=404, detail="Support thread not found")

    thread.status = "open"
    thread.updated_at = datetime.now(timezone.utc)
    db.add(
        models.SupportMessage(
            thread_id=thread.id,
            user_id=current_user.id,
            sender_role="user",
            message=payload.message.strip(),
        )
    )
    db.commit()
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages))
        .filter(models.SupportThread.id == thread.id)
        .first()
    )
    logger.info("support reply added user_id=%s thread_id=%s", current_user.id, thread.id)
    return serialize_support_thread(thread)


def validate_coupon_payload(payload):
    if payload.discount_type == "percentage" and payload.discount_value > 100:
        raise HTTPException(status_code=400, detail="Percentage discount cannot be more than 100%.")
    if payload.usage_type == "limited" and not payload.max_uses:
        raise HTTPException(status_code=400, detail="Maximum uses is required for limited coupons.")
    if payload.max_cart_value is not None and payload.max_cart_value < payload.min_cart_value:
        raise HTTPException(status_code=400, detail="Maximum cart value must be greater than minimum cart value.")


@app.get("/admin/coupons")
def admin_list_coupons(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    coupons = db.query(models.Coupon).order_by(models.Coupon.created_at.desc()).all()
    return [serialize_coupon(coupon) for coupon in coupons]


@app.post("/admin/coupons")
def admin_create_coupon(
    payload: schemas.CouponCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    validate_coupon_payload(payload)
    coupon = models.Coupon(
        code=payload.code,
        discount_type=payload.discount_type,
        discount_value=payload.discount_value,
        usage_type=payload.usage_type,
        max_uses=payload.max_uses if payload.usage_type == "limited" else None,
        remaining_uses=payload.max_uses if payload.usage_type == "limited" else None,
        min_cart_value=payload.min_cart_value,
        max_cart_value=payload.max_cart_value,
        status=payload.status,
    )
    try:
        db.add(coupon)
        db.commit()
        db.refresh(coupon)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Coupon code already exists.")
    logger.info("admin created coupon admin_id=%s code=%s", current_user.id, coupon.code)
    return serialize_coupon(coupon)


@app.put("/admin/coupons/{coupon_id}")
def admin_update_coupon(
    coupon_id: int,
    payload: schemas.CouponUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    coupon = db.query(models.Coupon).filter(models.Coupon.id == coupon_id).first()
    if not coupon or coupon.status == "deleted":
        raise HTTPException(status_code=404, detail="Coupon not found")

    next_payload = {
        "discount_type": payload.discount_type or coupon.discount_type,
        "discount_value": payload.discount_value if payload.discount_value is not None else coupon.discount_value,
        "usage_type": payload.usage_type or coupon.usage_type,
        "max_uses": payload.max_uses if payload.max_uses is not None else coupon.max_uses,
        "min_cart_value": payload.min_cart_value if payload.min_cart_value is not None else (coupon.min_cart_value or 0),
        "max_cart_value": payload.max_cart_value if payload.max_cart_value is not None else coupon.max_cart_value,
    }
    validate_coupon_payload(type("CouponPayload", (), next_payload))

    if payload.code is not None:
        coupon.code = payload.code
    coupon.discount_type = next_payload["discount_type"]
    coupon.discount_value = next_payload["discount_value"]
    coupon.usage_type = next_payload["usage_type"]
    coupon.min_cart_value = next_payload["min_cart_value"]
    coupon.max_cart_value = next_payload["max_cart_value"]
    if coupon.usage_type == "limited":
        coupon.max_uses = next_payload["max_uses"]
        coupon.remaining_uses = max((coupon.max_uses or 0) - (coupon.total_uses or 0), 0)
        if coupon.remaining_uses == 0:
            coupon.status = "expired"
    else:
        coupon.max_uses = None
        coupon.remaining_uses = None
    if payload.status is not None and not (coupon.usage_type == "limited" and coupon.remaining_uses == 0):
        coupon.status = payload.status
    coupon.updated_at = datetime.now(timezone.utc)

    try:
        db.commit()
        db.refresh(coupon)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Coupon code already exists.")
    logger.info("admin updated coupon admin_id=%s code=%s", current_user.id, coupon.code)
    return serialize_coupon(coupon)


@app.patch("/admin/coupons/{coupon_id}/disable")
def admin_disable_coupon(
    coupon_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    coupon = db.query(models.Coupon).filter(models.Coupon.id == coupon_id).first()
    if not coupon or coupon.status == "deleted":
        raise HTTPException(status_code=404, detail="Coupon not found")
    coupon.status = "inactive"
    coupon.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(coupon)
    logger.info("admin disabled coupon admin_id=%s code=%s", current_user.id, coupon.code)
    return serialize_coupon(coupon)


@app.delete("/admin/coupons/{coupon_id}")
def admin_delete_coupon(
    coupon_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    coupon = db.query(models.Coupon).filter(models.Coupon.id == coupon_id).first()
    if not coupon:
        raise HTTPException(status_code=404, detail="Coupon not found")
    coupon.status = "deleted"
    coupon.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(coupon)
    logger.info("admin deleted coupon admin_id=%s code=%s", current_user.id, coupon.code)
    return serialize_coupon(coupon)


PAYMENT_APPROVED_STATUSES = (
    "approved", "batched", "printing", "printing_completed", "binding_packaging",
    "ready_for_delivery", "out_for_delivery", "delivered",
)
PAYMENT_STATUS_FILTERS = ("pending", "approved", "rejected", "all")
PAYMENT_SEARCH_MODES = ("utr", "transaction_id", "name", "phone", "order_id")
PAYMENT_FLAG_REASONS = {"Suspicious payment", "Duplicate transaction"}


def payment_reference_present():
    """SQL condition: the customer has actually submitted a UTR for this order."""
    return or_(
        and_(models.Order.utr_number.isnot(None), models.Order.utr_number != ""),
        and_(models.Order.utr.isnot(None), models.Order.utr != ""),
    )


def payment_submission_present():
    """Payment details are in: a UTR was submitted, or an order fully covered by the wallet was confirmed."""
    return or_(
        payment_reference_present(),
        and_(models.Order.payment_method == "WALLET", models.Order.payment_submitted_at.isnot(None)),
    )


def payment_submission_time():
    return func.coalesce(models.Order.payment_submitted_at, models.Order.created_at)


def load_payment_order(db: Session, order_id: int):
    return (
        db.query(models.Order)
        .options(
            selectinload(models.Order.items),
            joinedload(models.Order.user),
            joinedload(models.Order.batch),
        )
        .filter(models.Order.id == order_id)
        .first()
    )


def record_payment_decision(
    db: Session,
    order_id: int,
    decision: str,
    admin: models.User,
    *,
    reason: str | None = None,
    notes: str | None = None,
    require_submitted: bool = True,
):
    """Approve or reject a payment. This is the only place a verification decision is written.

    The decision is one conditional UPDATE (`WHERE status = 'pending_verification'`), so it is atomic: if two
    admins act at the same moment only one UPDATE matches a row and the other gets "already verified". Nothing is
    deleted and the customer's UTR, transaction ID, amount and details are left exactly as submitted.
    """
    now = now_utc()
    if decision == "approved":
        values = {
            "status": "approved",
            "payment_status": "approved",
            "verified_at": now,
            "verified_by": admin.username,
        }
    else:
        values = {
            "status": "rejected",
            "payment_status": "rejected",
            "rejected_at": now,
            "rejected_by": admin.username,
            "rejection_reason": reason,
            "admin_notes": notes,
        }
        if reason in PAYMENT_FLAG_REASONS:
            values["fraud_flag"] = True

    query = db.query(models.Order).filter(
        models.Order.id == order_id,
        models.Order.status.in_(("pending_verification", "pending_admin_review")),
    )
    if require_submitted:
        query = query.filter(payment_submission_present())
    updated = query.update(values, synchronize_session=False)

    if updated != 1:
        db.rollback()
        existing = db.query(models.Order).filter(models.Order.id == order_id).first()
        if existing is None:
            raise HTTPException(status_code=404, detail="Payment not found.")
        if existing.status not in {"pending_verification", "pending_admin_review"}:
            raise HTTPException(status_code=409, detail=PAYMENT_ALREADY_VERIFIED_MESSAGE)
        raise HTTPException(status_code=409, detail="No payment details have been submitted for this order yet.")

    # Same transaction as the decision, so the payment status, wallet money and referral reward always agree.
    try:
        db.expire_all()
        decided_order = db.query(models.Order).filter(models.Order.id == order_id).first()
        if decision == "approved":
            place_wallet_hold(db, decided_order)  # a no-op unless the order used wallet money and no hold exists yet
            settle_wallet_spend(db, order_id, captured=True)
            evaluate_referral_reward(db, decided_order)
        else:
            settle_wallet_spend(db, order_id, captured=False)  # the held money goes back to the customer
        db.add(models.PaymentDecisionEvent(
            order_id=decided_order.id, actor_id=admin.id, actor_username=admin.username,
            actor_role="admin", event=f"admin_{decision}", previous_status="pending_verification",
            new_status=decided_order.status, reason=reason, notes=notes,
        ))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return load_payment_order(db, order_id)


def record_accountant_payment_decision(
    db: Session, order_id: int, decision: str, accountant: models.User, *, reason: str | None = None, notes: str | None = None,
):
    """Atomic first-pass review; a rejection deliberately remains in the admin queue."""
    now = now_utc()
    if decision == "approved":
        values = {"status": "approved", "payment_status": "approved", "verified_at": now, "verified_by": accountant.username}
        event, new_status = "accountant_approved", "approved"
    else:
        values = {
            "status": "pending_admin_review", "payment_status": "accountant_rejected_review",
            "rejected_at": now, "rejected_by": accountant.username, "rejection_reason": reason, "admin_notes": notes,
        }
        event, new_status = "accountant_rejected", "pending_admin_review"

    updated = (db.query(models.Order).filter(models.Order.id == order_id, models.Order.status == "pending_verification")
               .filter(payment_submission_present()).update(values, synchronize_session=False))
    if updated != 1:
        db.rollback()
        existing = db.query(models.Order).filter(models.Order.id == order_id).first()
        if not existing:
            raise HTTPException(status_code=404, detail="Payment not found.")
        raise HTTPException(status_code=409, detail="This payment has already been reviewed.")
    try:
        db.expire_all()
        order = db.query(models.Order).filter(models.Order.id == order_id).first()
        if decision == "approved":
            place_wallet_hold(db, order)
            settle_wallet_spend(db, order_id, captured=True)
            evaluate_referral_reward(db, order)
        db.add(models.PaymentDecisionEvent(
            order_id=order.id, actor_id=accountant.id, actor_username=accountant.username,
            actor_role="accountant", event=event, previous_status="pending_verification",
            new_status=new_status, reason=reason, notes=notes,
        ))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return load_payment_order(db, order_id)


def payment_record_category(order: models.Order) -> str:
    if order.status in {"pending_verification", "pending_admin_review"}:
        return "pending"
    if order.status == "rejected":
        return "rejected"
    if order.status in PAYMENT_APPROVED_STATUSES:
        return "approved"
    return order.status or "unknown"


def build_payment_history(order: models.Order) -> list[dict]:
    """Read-only timeline derived from the audit columns (there is no endpoint that edits it)."""
    events = []
    if order.utr_number or order.utr or (order.payment_method == "WALLET" and order.payment_submitted_at):
        events.append({
            "event": "submitted",
            "label": "Payment submitted",
            "at": iso_utc(order.payment_submitted_at or order.created_at),
            "by": order.user_name,
        })
    if order.status == "rejected" or order.rejected_at:
        events.append({
            "event": "rejected",
            "label": "Payment rejected",
            "at": iso_utc(order.rejected_at),
            "by": order.rejected_by,
            "reason": order.rejection_reason,
            "notes": order.admin_notes,
        })
    if order.status in PAYMENT_APPROVED_STATUSES or order.verified_at:
        events.append({
            "event": "approved",
            "label": "Payment approved",
            "at": iso_utc(order.verified_at),
            "by": order.verified_by,
        })
    if order.delivered_at:
        events.append({"event": "delivered", "label": "Order delivered", "at": iso_utc(order.delivered_at), "by": None})
    for decision in sorted(order.payment_decisions, key=lambda item: item.created_at or datetime.min):
        events.append({
            "event": decision.event,
            "label": decision.event.replace("_", " ").title(),
            "at": iso_utc(decision.created_at), "by": decision.actor_username,
            "role": decision.actor_role, "reason": decision.reason, "notes": decision.notes,
        })
    return events


def serialize_payment_record(order: models.Order) -> dict:
    """Admin-only view of a payment submission, including everything needed to compare it with the UPI app."""
    user = order.user
    items = []
    for item in order.items:
        custom_pdf = is_custom_pdf_item(item)
        items.append({
            "id": item.id,
            "item_type": item.item_type,
            "name": (order_item_file_name(item) if custom_pdf else item.item_name) or "Unnamed item",
            "quantity": item.quantity,
            "print_type": item.print_type,
            "mode": item.mode,
            "is_custom_pdf": custom_pdf,
            "stored_filename": item.stored_filename,
            "original_filename": item.original_filename,
        })
    return {
        "order_id": order.id,
        "order_ref": f"BP{order.id}",
        "category": payment_record_category(order),
        "order_status": order.status,
        "amount": float(order.total_amount or order.amount or 0),
        "subtotal_amount": float(getattr(order, "subtotal_amount", None) or order.total_amount or 0),
        "coupon_code": getattr(order, "coupon_code", None),
        "coupon_discount": float(getattr(order, "coupon_discount", 0) or 0),
        "wallet_amount": paise_to_rupees(getattr(order, "wallet_amount_paise", 0)),
        "customer": {
            "name": order.user_name or (user.username if user else ""),
            "phone": order.phone_number or order.contact_number,
            "alternate_phone": order.alternate_contact_number,
            "username": user.username if user else None,
        },
        "payment": {
            "utr": order.utr_number or order.utr,
            "transaction_id": order.transaction_id or None,
            "method": order.payment_method,
        },
        "delivery": {
            "type": order.delivery_type,
            "hostel": order.hostel_name or order.hostel,
            "contact_number": order.contact_number,
        },
        "items": items,
        "vendor_total_cost": order.vendor_total_cost,
        "profit": order.profit,
        "batch_id": order.batch.batch_id if order.batch else None,
        "created_at": iso_utc(order.created_at),
        "submitted_at": iso_utc(order.payment_submitted_at or order.created_at),
        "verified_at": iso_utc(order.verified_at),
        "verified_by": order.verified_by,
        "rejected_at": iso_utc(order.rejected_at),
        "rejected_by": order.rejected_by,
        "rejection_reason": order.rejection_reason,
        "admin_notes": order.admin_notes,
        "flagged_for_review": bool(order.fraud_flag),
        "review_note": order.verification_notes,
        "history": build_payment_history(order),
    }


def serialize_accountant_payment_record(order: models.Order) -> dict:
    """Operational payment view: enough to verify/fulfil, never profitability data."""
    record = serialize_payment_record(order)
    record.pop("vendor_total_cost", None)
    record.pop("profit", None)
    return record


def apply_payment_status_filter(query, status_filter: str):
    pending = and_(models.Order.status.in_(("pending_verification", "pending_admin_review")), payment_submission_present())
    approved = models.Order.status.in_(PAYMENT_APPROVED_STATUSES)
    rejected = models.Order.status == "rejected"
    if status_filter == "pending":
        return query.filter(pending)
    if status_filter == "approved":
        return query.filter(approved)
    if status_filter == "rejected":
        return query.filter(rejected)
    return query.filter(or_(pending, approved, rejected))


def apply_payment_search(query, search_by: str, term: str):
    """Backend search. UTR / transaction ID / order ID are exact; name and phone match any part."""
    lowered = term.lower()
    if search_by == "utr":
        return query.filter(or_(func.lower(models.Order.utr_number) == lowered, func.lower(models.Order.utr) == lowered))
    if search_by == "transaction_id":
        return query.filter(func.lower(models.Order.transaction_id) == lowered)
    if search_by == "name":
        return query.filter(func.lower(models.Order.user_name).contains(lowered, autoescape=True))
    if search_by == "phone":
        digits = re.sub(r"\D", "", term)
        if len(digits) < 3:
            raise HTTPException(status_code=400, detail="Enter at least 3 digits of the phone number.")
        return query.filter(
            or_(
                models.Order.phone_number.contains(digits, autoescape=True),
                models.Order.contact_number.contains(digits, autoescape=True),
                models.Order.alternate_contact_number.contains(digits, autoescape=True),
            )
        )
    match = re.fullmatch(r"(?:bp|#)?\s*(\d{1,12})", lowered)
    if not match:
        return query.filter(models.Order.id == -1)
    return query.filter(models.Order.id == int(match.group(1)))


def payment_status_counts(db: Session) -> dict:
    def count(condition):
        return db.query(func.count(models.Order.id)).filter(condition).scalar() or 0

    return {
        "pending": count(and_(models.Order.status.in_(("pending_verification", "pending_admin_review")), payment_submission_present())),
        "approved": count(models.Order.status.in_(PAYMENT_APPROVED_STATUSES)),
        "rejected": count(models.Order.status == "rejected"),
    }


@app.get("/admin/payments")
def admin_payments(
    status: str = Query("pending"),
    q: str | None = Query(None, max_length=120),
    search_by: str = Query("utr"),
    date_from: date_type | None = Query(None),
    date_to: date_type | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    if status not in PAYMENT_STATUS_FILTERS:
        raise HTTPException(status_code=400, detail="Choose Pending, Approved, Rejected or All.")
    if search_by not in PAYMENT_SEARCH_MODES:
        raise HTTPException(status_code=400, detail="Choose what to search by.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="Start date must be on or before the end date.")

    term = (q or "").strip()
    try:
        query = apply_payment_status_filter(db.query(models.Order), status)
        if term:
            query = apply_payment_search(query, search_by, term)
        submission_time = payment_submission_time()
        if date_from:
            query = query.filter(submission_time >= datetime.combine(date_from, datetime.min.time()))
        if date_to:
            query = query.filter(submission_time < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))

        total = query.order_by(None).count()
        if status == "pending":
            ordering = (submission_time.asc(), models.Order.id.asc())
        else:
            activity = func.coalesce(
                models.Order.rejected_at,
                models.Order.verified_at,
                models.Order.payment_submitted_at,
                models.Order.created_at,
            )
            ordering = (activity.desc(), models.Order.id.desc())
        orders = (
            query.options(
                selectinload(models.Order.items),
                joinedload(models.Order.user),
                joinedload(models.Order.batch),
            )
            .order_by(*ordering)
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        counts = payment_status_counts(db)
    except HTTPException:
        raise
    except Exception:
        logger.exception("admin payment list failed admin_id=%s", current_user.id)
        raise HTTPException(status_code=500, detail="Unable to load payments.")

    return {
        "items": [serialize_payment_record(order) for order in orders],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
        "counts": counts,
        "status": status,
        "search": {
            "by": search_by,
            "q": term,
            "match": "contains" if search_by in ("name", "phone") else "exact",
        },
    }


@app.get("/admin/payments/{order_id}")
def admin_payment_detail(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    order = load_payment_order(db, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Payment not found.")
    return serialize_payment_record(order)


@app.get("/accountant/payments")
def accountant_payments(
    status: str = Query("pending"), q: str | None = Query(None, max_length=120), search_by: str = Query("utr"),
    date_from: date_type | None = Query(None), date_to: date_type | None = Query(None), page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100), db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_accountant_user),
):
    # Reuse established filtering/pagination, then redact profitability fields.
    payload = admin_payments(status, q, search_by, date_from, date_to, page, page_size, db, current_user)
    payload["items"] = [serialize_accountant_payment_record(load_payment_order(db, item["order_id"])) for item in payload["items"]]
    return payload


@app.get("/accountant/payments/{order_id}")
def accountant_payment_detail(order_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_accountant_user)):
    order = load_payment_order(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Payment not found.")
    return serialize_accountant_payment_record(order)


def _payment_decision_response(order: models.Order, message: str) -> dict:
    return {
        "message": message,
        "payment": serialize_payment_record(order),
        "order": serialize_order(order, include_user=True),
    }


@app.post("/admin/payments/{order_id}/approve")
def approve_payment(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    try:
        order = record_payment_decision(db, order_id, "approved", current_user)
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        logger.exception("payment approval failed admin_id=%s order_id=%s", current_user.id, order_id)
        raise HTTPException(status_code=500, detail="Unable to approve payment.")

    logger.info("admin approved payment admin_id=%s order_id=%s", current_user.id, order_id)
    return _payment_decision_response(order, "Payment approved.")


@app.post("/admin/payments/{order_id}/reject")
def reject_payment(
    order_id: int,
    payload: schemas.PaymentRejectRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    try:
        order = record_payment_decision(
            db, order_id, "rejected", current_user, reason=payload.reason, notes=payload.notes
        )
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        logger.exception("payment rejection failed admin_id=%s order_id=%s", current_user.id, order_id)
        raise HTTPException(status_code=500, detail="Unable to reject payment.")

    logger.info("admin rejected payment admin_id=%s order_id=%s reason=%s", current_user.id, order_id, payload.reason)
    return _payment_decision_response(order, "Payment rejected.")


@app.post("/admin/payments/{order_id}/override-reject")
def admin_override_accountant_approval(
    order_id: int, payload: schemas.PaymentRejectRequest, db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    """Reverse an accountant acceptance before fulfilment starts; never erase its audit event."""
    now = now_utc()
    updated = (db.query(models.Order).filter(models.Order.id == order_id, models.Order.status == "approved")
               .update({"status": "rejected", "payment_status": "rejected", "rejected_at": now,
                        "rejected_by": current_user.username, "rejection_reason": payload.reason,
                        "admin_notes": payload.notes}, synchronize_session=False))
    if updated != 1:
        db.rollback()
        existing = db.query(models.Order).filter(models.Order.id == order_id).first()
        if not existing:
            raise HTTPException(status_code=404, detail="Payment not found.")
        raise HTTPException(status_code=409, detail="Only an approved order that has not entered fulfilment can be overridden.")
    try:
        db.add(models.PaymentDecisionEvent(
            order_id=order_id, actor_id=current_user.id, actor_username=current_user.username, actor_role="admin",
            event="admin_override_rejected", previous_status="approved", new_status="rejected",
            reason=payload.reason, notes=payload.notes,
        ))
        settle_wallet_spend(db, order_id, captured=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    order = load_payment_order(db, order_id)
    return _payment_decision_response(order, "Accountant acceptance reversed by Admin.")


@app.post("/accountant/payments/{order_id}/approve")
def accountant_approve_payment(order_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_accountant_user)):
    if current_user.role != "accountant":
        raise HTTPException(status_code=403, detail="Only an accountant can submit this review.")
    order = record_accountant_payment_decision(db, order_id, "approved", current_user)
    return {"message": "Payment accepted by accountant.", "payment": serialize_accountant_payment_record(order), "order": serialize_order(order, include_user=True)}


@app.post("/accountant/payments/{order_id}/reject")
def accountant_reject_payment(
    order_id: int, payload: schemas.PaymentRejectRequest, db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_accountant_user),
):
    if current_user.role != "accountant":
        raise HTTPException(status_code=403, detail="Only an accountant can submit this review.")
    order = record_accountant_payment_decision(db, order_id, "rejected", current_user, reason=payload.reason, notes=payload.notes)
    return {"message": "Payment rejected by accountant and sent to Admin review.", "payment": serialize_accountant_payment_record(order), "order": serialize_order(order, include_user=True)}


# =====================================================================================================
# Refer & Earn: referral codes, reward eligibility and the referral wallet ledger
# =====================================================================================================
# Money here is always integer paise. The wallet is an append-only ledger (models.WalletTransaction): balances
# are calculated from it on every request and never stored, so they cannot drift or be edited by hand.
REFERRAL_SETTING_PREFIX = "referral_"
REFERRAL_CONFIG_DEFAULTS = {
    "enabled": False,  # nothing is rewarded until an admin turns the programme on and sets an amount
    "reward_paise": 0,
    "min_order_paise": 0,
    "max_reward_paise": 0,  # 0 = no limit per referrer
    "eligible_status": "approved",
    "wallet_enabled": True,
    "wallet_only_orders": False,
    "link_base_url": "",
    "description": "",
}
REFERRAL_ELIGIBLE_ORDER_STATUSES = {
    "approved": PAYMENT_APPROVED_STATUSES,  # payment authenticated by an admin
    "delivered": ("delivered",),
}
REFERRAL_IN_PROGRESS_ORDER_STATUSES = ("pending_verification", "approved", "batched", "printing", "ready_for_delivery")
REFERRAL_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
REFERRAL_SHARE_MESSAGE = "Join BatPrint using my referral link and enjoy convenient book ordering!"
WALLET_TYPE_LABELS = {
    "referral_reward": "Referral reward",
    "reward_reversal": "Reward reversed",
    "order_spend": "Used on an order",
}
WALLET_STATUS_LABELS = {
    "posted": "Completed",
    "held": "On hold until the order is approved",
    "released": "Returned to your balance",
}


def rupees_to_paise(value) -> int:
    return int(round(float(value or 0) * 100))


def paise_to_rupees(value) -> float:
    return round((value or 0) / 100, 2)


def new_wallet_txn_ref() -> str:
    return f"WT-{uuid.uuid4().hex[:12].upper()}"


# ---- configuration (admin controlled, stored in the existing app_settings table) ---------------------------
def get_referral_config(db: Session) -> dict:
    stored = {
        row.key: row.value
        for row in db.query(models.AppSetting).filter(models.AppSetting.key.startswith(REFERRAL_SETTING_PREFIX)).all()
    }
    config = dict(REFERRAL_CONFIG_DEFAULTS)

    def raw(name):
        return stored.get(f"{REFERRAL_SETTING_PREFIX}{name}")

    for name in ("enabled", "wallet_enabled", "wallet_only_orders"):
        if raw(name) is not None:
            config[name] = raw(name) == "1"
    for name in ("reward_paise", "min_order_paise", "max_reward_paise"):
        if raw(name) not in (None, ""):
            try:
                config[name] = max(0, int(raw(name)))
            except ValueError:
                logger.warning("invalid referral setting %s=%s", name, raw(name))
    if raw("eligible_status") in REFERRAL_ELIGIBLE_ORDER_STATUSES:
        config["eligible_status"] = raw("eligible_status")
    config["link_base_url"] = raw("link_base_url") or ""
    config["description"] = raw("description") or ""
    return config


def set_referral_config(db: Session, payload: schemas.ReferralConfigUpdate) -> dict:
    values = {
        "enabled": "1" if payload.enabled else "0",
        "reward_paise": str(rupees_to_paise(payload.reward_amount)),
        "min_order_paise": str(rupees_to_paise(payload.min_order_amount)),
        "max_reward_paise": str(rupees_to_paise(payload.max_reward_per_user)),
        "eligible_status": payload.eligible_status,
        "wallet_enabled": "1" if payload.wallet_enabled else "0",
        "wallet_only_orders": "1" if payload.wallet_only_orders else "0",
        "link_base_url": payload.link_base_url or "",
        "description": payload.description or "",
    }
    for name, value in values.items():
        key = f"{REFERRAL_SETTING_PREFIX}{name}"
        setting = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
        if setting:
            setting.value = value
        else:
            db.add(models.AppSetting(key=key, value=value))
    db.commit()
    return get_referral_config(db)


def serialize_referral_config(config: dict) -> dict:
    """Admin view of the configuration (rupees; the stored paise never reach the frontend)."""
    return {
        "enabled": config["enabled"],
        "reward_amount": paise_to_rupees(config["reward_paise"]),
        "currency": "INR",
        "min_order_amount": paise_to_rupees(config["min_order_paise"]),
        "max_reward_per_user": paise_to_rupees(config["max_reward_paise"]),
        "eligible_status": config["eligible_status"],
        "wallet_enabled": config["wallet_enabled"],
        "wallet_only_orders": config["wallet_only_orders"],
        "link_base_url": config["link_base_url"],
        "description": config["description"],
    }


def serialize_referral_program(config: dict) -> dict:
    """What a customer may know about the programme. Every amount comes from the admin configuration."""
    return {
        "enabled": config["enabled"],
        "reward_amount": paise_to_rupees(config["reward_paise"]),
        "currency": "INR",
        "min_order_amount": paise_to_rupees(config["min_order_paise"]),
        "eligible_status": config["eligible_status"],
        "wallet_enabled": config["wallet_enabled"],
        "wallet_only_orders": config["wallet_only_orders"],
        "description": config["description"],
    }


# ---- referral codes and attribution -----------------------------------------------------------------------
def generate_referral_code(db: Session, username: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9]", "", username or "").upper()[:4] or "BP"
    for length in (4, 4, 4, 5, 6):
        candidate = prefix + "".join(secrets.choice(REFERRAL_CODE_ALPHABET) for _ in range(length))
        if not db.query(models.User.id).filter(models.User.referral_code == candidate).first():
            return candidate
    raise RuntimeError("Unable to generate a unique referral code")


def ensure_referral_code(db: Session, user: models.User) -> str:
    """Give the user a permanent code the first time it is needed. The server is the only thing that sets it."""
    if user.referral_code:
        return user.referral_code
    for _ in range(5):
        code = generate_referral_code(db, user.username)
        try:
            db.query(models.User).filter(models.User.id == user.id, models.User.referral_code.is_(None)).update(
                {"referral_code": code}, synchronize_session=False
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            continue
        db.refresh(user)
        if user.referral_code:
            return user.referral_code
    raise HTTPException(status_code=500, detail="Unable to create your referral code. Please try again.")


def build_referral_link(config: dict, code: str) -> str:
    base = (config.get("link_base_url") or "").strip().rstrip("/")
    if not base:
        configured = [origin.strip().rstrip("/") for origin in os.getenv("FRONTEND_URL", "").split(",") if origin.strip()]
        base = configured[0] if configured else DEFAULT_CORS_ORIGINS[1]
    return f"{base}/refer/{code}"


def attribute_referral(db: Session, new_user: models.User, code: str | None):
    """Link a brand-new account to whoever invited them. The referrer is derived from the code on the server;
    no client-supplied user id or amount is ever trusted, and a user can be referred only once."""
    normalized = (code or "").strip().upper()
    if not normalized:
        return None
    if not get_referral_config(db)["enabled"]:
        return None
    referrer = db.query(models.User).filter(models.User.referral_code == normalized).first()
    if referrer is None or referrer.id == new_user.id:
        return None
    referral = models.Referral(
        referrer_user_id=referrer.id,
        referred_user_id=new_user.id,
        referral_code=normalized,
        status="pending",
    )
    db.add(referral)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return referral


# ---- wallet ledger ----------------------------------------------------------------------------------------
def wallet_totals(db: Session, user_id: int) -> dict:
    rows = (
        db.query(
            models.WalletTransaction.direction,
            models.WalletTransaction.status,
            models.WalletTransaction.type,
            func.coalesce(func.sum(models.WalletTransaction.amount_paise), 0),
        )
        .filter(models.WalletTransaction.user_id == user_id, models.WalletTransaction.status.in_(("posted", "held")))
        .group_by(models.WalletTransaction.direction, models.WalletTransaction.status, models.WalletTransaction.type)
        .all()
    )
    credits = debits = earned = spent = 0
    for direction, status, txn_type, amount in rows:
        amount = int(amount or 0)
        if direction == "credit":
            credits += amount
        else:
            debits += amount  # held spends already reduce what can be used
        if txn_type == "referral_reward" and status == "posted":
            earned += amount
        elif txn_type == "reward_reversal" and status == "posted":
            earned -= amount
        elif txn_type == "order_spend":
            spent += amount
    return {"available_paise": credits - debits, "earned_paise": earned, "spent_paise": spent}


def pending_reward_paise(db: Session, user_id: int, config: dict) -> int:
    """Rewards that are on the way: referred friends who have an order in progress but no credited reward yet."""
    if not config["enabled"] or config["reward_paise"] <= 0:
        return 0
    in_progress = (
        db.query(func.count(func.distinct(models.Referral.id)))
        .join(models.Order, models.Order.user_id == models.Referral.referred_user_id)
        .filter(
            models.Referral.referrer_user_id == user_id,
            models.Referral.status.in_(("pending", "eligible")),
            models.Order.status.in_(REFERRAL_IN_PROGRESS_ORDER_STATUSES),
        )
        .scalar()
        or 0
    )
    return in_progress * config["reward_paise"]


def serialize_wallet_summary(db: Session, user_id: int, config: dict) -> dict:
    totals = wallet_totals(db, user_id)
    return {
        "available": paise_to_rupees(max(0, totals["available_paise"])),
        "pending_rewards": paise_to_rupees(pending_reward_paise(db, user_id, config)),
        "total_earned": paise_to_rupees(max(0, totals["earned_paise"])),
        "total_spent": paise_to_rupees(totals["spent_paise"]),
        "wallet_enabled": config["wallet_enabled"],
        "wallet_only_orders": config["wallet_only_orders"],
    }


def lock_wallet(db: Session, user_id: int):
    """Serialise wallet spending per user: concurrent requests queue up on this row lock (PostgreSQL)."""
    db.query(models.User).filter(models.User.id == user_id).with_for_update().first()


def compute_wallet_application(db: Session, user_id: int, payable: float, requested, config: dict) -> int:
    """Validate how much referral balance a customer wants to apply to an order. Returns integer paise."""
    requested_paise = rupees_to_paise(requested)
    if requested_paise <= 0:
        return 0
    if not config["wallet_enabled"]:
        raise HTTPException(status_code=400, detail="Referral balance can't be used right now.")
    available = max(0, wallet_totals(db, user_id)["available_paise"])
    if requested_paise > available:
        raise HTTPException(status_code=400, detail=f"You only have ₹{paise_to_rupees(available):g} of referral balance available.")
    payable_paise = rupees_to_paise(payable)
    if requested_paise > payable_paise:
        raise HTTPException(status_code=400, detail=f"You can apply at most ₹{paise_to_rupees(payable_paise):g} to this order.")
    if requested_paise == payable_paise and not config["wallet_only_orders"]:
        raise HTTPException(
            status_code=400,
            detail="Referral balance can't pay for a whole order right now. Please apply a smaller amount.",
        )
    return requested_paise


def place_wallet_hold(db: Session, order: models.Order):
    """Reserve the order's wallet amount at the moment payment details are submitted.

    The hold is what stops double-spending: it immediately lowers the spendable balance, but nothing is really
    spent until an admin approves the payment (see settle_wallet_spend). Repeating the call is harmless.
    """
    amount = order.wallet_amount_paise or 0
    if amount <= 0:
        return
    key = f"spend:{order.id}"
    if db.query(models.WalletTransaction.id).filter(models.WalletTransaction.idempotency_key == key).first():
        return
    lock_wallet(db, order.user_id)
    if amount > wallet_totals(db, order.user_id)["available_paise"]:
        raise HTTPException(
            status_code=409,
            detail="Your referral balance has changed since you applied it. Please go back to checkout and apply it again.",
        )
    db.add(
        models.WalletTransaction(
            txn_ref=new_wallet_txn_ref(),
            user_id=order.user_id,
            amount_paise=amount,
            direction="debit",
            type="order_spend",
            status="held",
            reason=f"Applied to order BP{order.id}",
            idempotency_key=key,
            order_id=order.id,
        )
    )
    db.flush()


def settle_wallet_spend(db: Session, order_id: int, captured: bool):
    """Approved payment -> the held amount is really spent. Rejected -> it goes back to the customer."""
    db.query(models.WalletTransaction).filter(
        models.WalletTransaction.order_id == order_id,
        models.WalletTransaction.type == "order_spend",
        models.WalletTransaction.status == "held",
    ).update({"status": "posted" if captured else "released", "updated_at": now_utc()}, synchronize_session=False)


# ---- reward eligibility and crediting ---------------------------------------------------------------------
def referrer_net_rewards_paise(db: Session, referrer_id: int) -> int:
    rows = (
        db.query(models.WalletTransaction.type, func.coalesce(func.sum(models.WalletTransaction.amount_paise), 0))
        .filter(
            models.WalletTransaction.user_id == referrer_id,
            models.WalletTransaction.status == "posted",
            models.WalletTransaction.type.in_(("referral_reward", "reward_reversal")),
        )
        .group_by(models.WalletTransaction.type)
        .all()
    )
    totals = {txn_type: int(amount or 0) for txn_type, amount in rows}
    return totals.get("referral_reward", 0) - totals.get("reward_reversal", 0)


def _shares_contact_with_referrer(db: Session, referral: models.Referral, order: models.Order) -> bool:
    referred_numbers = {number for number in (order.phone_number, order.contact_number, order.alternate_contact_number) if number}
    if not referred_numbers:
        return False
    rows = (
        db.query(models.Order.phone_number, models.Order.contact_number, models.Order.alternate_contact_number)
        .filter(models.Order.user_id == referral.referrer_user_id)
        .all()
    )
    referrer_numbers = {number for row in rows for number in row if number}
    return bool(referred_numbers & referrer_numbers)


def credit_referral_reward(
    db: Session,
    referral_id: int,
    order_id: int,
    reward_paise: int,
    *,
    from_statuses=("pending",),
    admin: models.User | None = None,
    note: str | None = None,
) -> bool:
    """Move a referral to 'rewarded' and credit the referrer's wallet - at most once.

    The status change is one conditional UPDATE, so a repeated or concurrent call matches no row and does
    nothing; the ledger row's unique idempotency key is a second, independent guard against a double credit.
    """
    now = now_utc()
    values = {
        "status": "rewarded",
        "qualifying_order_id": order_id,
        "reward_paise": reward_paise,
        "credited_at": now,
        "resolved_at": now,
    }
    if admin is not None:
        values.update({"reviewed_by": admin.username, "review_note": note})
    updated = (
        db.query(models.Referral)
        .filter(models.Referral.id == referral_id, models.Referral.status.in_(from_statuses))
        .update(values, synchronize_session=False)
    )
    if updated != 1:
        return False
    referrer_id = db.query(models.Referral.referrer_user_id).filter(models.Referral.id == referral_id).scalar()
    db.add(
        models.WalletTransaction(
            txn_ref=new_wallet_txn_ref(),
            user_id=referrer_id,
            amount_paise=reward_paise,
            direction="credit",
            type="referral_reward",
            status="posted",
            reason=f"Referral reward for order BP{order_id}",
            idempotency_key=f"reward:{referral_id}",
            referral_id=referral_id,
            order_id=order_id,
            created_by=admin.username if admin else None,
        )
    )
    db.flush()
    logger.info("referral reward credited referral_id=%s order_id=%s paise=%s", referral_id, order_id, reward_paise)
    return True


def evaluate_referral_reward(db: Session, order: models.Order):
    """Called whenever an order reaches a new status. Credits the referrer only when every rule is met."""
    referral = (
        db.query(models.Referral)
        .filter(models.Referral.referred_user_id == order.user_id, models.Referral.status == "pending")
        .first()
    )
    if referral is None:
        return
    config = get_referral_config(db)
    if not config["enabled"] or config["reward_paise"] <= 0:
        return
    if order.status not in REFERRAL_ELIGIBLE_ORDER_STATUSES[config["eligible_status"]]:
        return
    # The order's value is what the customer was charged plus any wallet money, so paying with the wallet
    # does not shrink an order below the minimum.
    if rupees_to_paise(order.total_amount) + (order.wallet_amount_paise or 0) < config["min_order_paise"]:
        return

    review_reasons = []
    if referral.referrer_user_id == order.user_id:
        review_reasons.append("Referrer and referred user are the same account")
    if order.fraud_flag:
        review_reasons.append("The qualifying order is flagged for review")
    if _shares_contact_with_referrer(db, referral, order):
        review_reasons.append("The referred order uses a contact number also used by the referrer")
    cap = config["max_reward_paise"]
    if cap > 0 and referrer_net_rewards_paise(db, referral.referrer_user_id) + config["reward_paise"] > cap:
        review_reasons.append("The referrer has reached the maximum reward limit")

    if review_reasons:
        # Nothing is rejected automatically: the referral waits, as 'eligible', for an admin decision.
        db.query(models.Referral).filter(models.Referral.id == referral.id, models.Referral.status == "pending").update(
            {"status": "eligible", "qualifying_order_id": order.id, "review_note": "; ".join(review_reasons)},
            synchronize_session=False,
        )
        return
    credit_referral_reward(db, referral.id, order.id, config["reward_paise"])


def reverse_referral_reward(db: Session, referral_id: int, admin: models.User, reason: str):
    """Undo a credited reward with a new, auditable debit. The original credit is never edited or deleted."""
    now = now_utc()
    updated = (
        db.query(models.Referral)
        .filter(models.Referral.id == referral_id, models.Referral.status == "rewarded")
        .update(
            {"status": "reversed", "reversed_at": now, "resolved_at": now, "review_note": reason, "reviewed_by": admin.username},
            synchronize_session=False,
        )
    )
    if updated != 1:
        raise HTTPException(status_code=409, detail="Only a rewarded referral can be reversed.")
    referral = db.query(models.Referral).filter(models.Referral.id == referral_id).first()
    db.add(
        models.WalletTransaction(
            txn_ref=new_wallet_txn_ref(),
            user_id=referral.referrer_user_id,
            amount_paise=referral.reward_paise or 0,
            direction="debit",
            type="reward_reversal",
            status="posted",
            reason=f"Reward reversed: {reason}",
            idempotency_key=f"reversal:{referral_id}",
            referral_id=referral_id,
            order_id=referral.qualifying_order_id,
            created_by=admin.username,
        )
    )
    db.flush()


# ---- serializers ------------------------------------------------------------------------------------------
def mask_username(username: str | None) -> str:
    value = username or ""
    return (value[:2] if len(value) > 2 else value[:1]) + "***" if value else "***"


def referral_status_label(status: str) -> str:
    return {
        "pending": "Pending",
        "eligible": "Eligible - under review",
        "rewarded": "Rewarded",
        "rejected": "Rejected",
        "reversed": "Reversed",
    }.get(status, status)


def serialize_user_referral(referral: models.Referral, referred: models.User | None) -> dict:
    """A referral as its referrer may see it: masked identity, no contact or payment details."""
    show_reward = referral.status in ("rewarded", "reversed")
    return {
        "id": referral.id,
        "referred": mask_username(referred.username if referred else None),
        "date": iso_utc(referral.created_at),
        "status": referral.status,
        "status_label": referral_status_label(referral.status),
        "reward_amount": paise_to_rupees(referral.reward_paise) if show_reward else None,
        "order_ref": f"BP{referral.qualifying_order_id}" if referral.qualifying_order_id and show_reward else None,
        "credited_at": iso_utc(referral.credited_at),
        "reversed_at": iso_utc(referral.reversed_at),
    }


def serialize_wallet_transaction(txn: models.WalletTransaction) -> dict:
    return {
        "txn_ref": txn.txn_ref,
        "type": txn.type,
        "label": WALLET_TYPE_LABELS.get(txn.type, txn.type),
        "direction": txn.direction,
        "amount": paise_to_rupees(txn.amount_paise),
        "status": txn.status,
        "status_label": WALLET_STATUS_LABELS.get(txn.status, txn.status),
        "reason": txn.reason if txn.type != "reward_reversal" else "A reward was reversed by BatPrint.",
        "order_ref": f"BP{txn.order_id}" if txn.order_id else None,
        "date": iso_utc(txn.created_at),
    }


# ---- customer endpoints -----------------------------------------------------------------------------------
@app.get("/referrals/me")
def my_referral_overview(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    config = get_referral_config(db)
    code = ensure_referral_code(db, current_user)
    counts = dict(
        db.query(models.Referral.status, func.count(models.Referral.id))
        .filter(models.Referral.referrer_user_id == current_user.id)
        .group_by(models.Referral.status)
        .all()
    )
    wallet = serialize_wallet_summary(db, current_user.id, config)
    return {
        "program": serialize_referral_program(config),
        "code": code,
        "link": build_referral_link(config, code),
        "share_message": REFERRAL_SHARE_MESSAGE,
        "stats": {
            "total_referrals": sum(counts.values()),
            "pending_referrals": counts.get("pending", 0) + counts.get("eligible", 0),
            "successful_referrals": counts.get("rewarded", 0),
            "rejected_referrals": counts.get("rejected", 0),
            "reversed_referrals": counts.get("reversed", 0),
            "total_earned": wallet["total_earned"],
        },
        "wallet": wallet,
    }


@app.get("/referrals/my-history")
def my_referral_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.Referral).filter(models.Referral.referrer_user_id == current_user.id)
    total = query.count()
    referrals = (
        query.order_by(models.Referral.created_at.desc(), models.Referral.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    referred_ids = [referral.referred_user_id for referral in referrals]
    users = {user.id: user for user in db.query(models.User).filter(models.User.id.in_(referred_ids)).all()} if referred_ids else {}
    return {
        "items": [serialize_user_referral(referral, users.get(referral.referred_user_id)) for referral in referrals],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
    }


@app.post("/referrals/validate")
def validate_referral_code(payload: schemas.ReferralValidateRequest, db: Session = Depends(get_db)):
    """Lets the signup screen confirm a code from a link. Reveals nothing about the owner."""
    code = payload.code.strip().upper()
    if not get_referral_config(db)["enabled"] or not code.isalnum():
        return {"valid": False}
    return {"valid": db.query(models.User.id).filter(models.User.referral_code == code).first() is not None}


@app.get("/wallet/balance")
def wallet_balance(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    return serialize_wallet_summary(db, current_user.id, get_referral_config(db))


@app.get("/wallet/transactions")
def wallet_transactions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.WalletTransaction).filter(models.WalletTransaction.user_id == current_user.id)
    total = query.count()
    rows = (
        query.order_by(models.WalletTransaction.created_at.desc(), models.WalletTransaction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [serialize_wallet_transaction(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
    }


@app.post("/cart/wallet/preview")
def preview_wallet_on_cart(
    payload: schemas.WalletPreviewRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """What checkout would charge if this much referral balance were applied. Nothing is reserved or spent."""
    items = db.query(models.CartItem).filter(models.CartItem.user_id == current_user.id).all()
    if not items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    subtotal = sum((item.total_price or item.calculated_price or 0) for item in items)
    delivery_total = sum((item.delivery_total_charge or 0) for item in items)
    coupon_discount = 0.0
    payable = subtotal + delivery_total
    if payload.coupon_code:
        coupon = validate_coupon_for_user(db, payload.coupon_code, current_user.id, subtotal)
        coupon_discount = coupon["discount"]
        payable = coupon["final_total"] + delivery_total

    config = get_referral_config(db)
    available = max(0, wallet_totals(db, current_user.id)["available_paise"])
    applied = compute_wallet_application(db, current_user.id, payable, payload.wallet_amount, config) if payload.wallet_amount else 0
    remaining = round(payable - paise_to_rupees(applied), 2)
    return {
        "subtotal": round(subtotal, 2),
        "delivery_upgrade_total": round(delivery_total, 2),
        "coupon_discount": coupon_discount,
        "wallet_available": paise_to_rupees(available),
        "wallet_applied": paise_to_rupees(applied),
        "payable": remaining,
        "wallet_enabled": config["wallet_enabled"],
        "wallet_only_orders": config["wallet_only_orders"],
        "wallet_only": applied > 0 and remaining <= 0,
    }


@app.post("/payment/confirm-wallet-order")
def confirm_wallet_order(
    payload: schemas.WalletOrderConfirm,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Finish an order the referral wallet covers completely. No UTR exists, so this replaces the UTR step;
    the order still waits in the admin's Pending Verification list for approval before it can be printed."""
    try:
        order = (
            db.query(models.Order)
            .filter(models.Order.id == payload.order_id, models.Order.user_id == current_user.id)
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order.payment_method != "WALLET" or (order.wallet_amount_paise or 0) <= 0 or rupees_to_paise(order.total_amount) != 0:
            raise HTTPException(status_code=400, detail="This order still needs a payment reference.")
        if order.payment_submitted_at is not None:
            return payment_submission_response(order)  # already confirmed: repeating the request is harmless
        _ensure_order_accepts_payment_details(order)

        place_wallet_hold(db, order)
        order.payment_submitted_at = now_utc()
        order.payment_status = "pending_verification"
        order.status = "pending_verification"
        append_verification_note(order, "Paid with referral wallet - awaiting admin confirmation")
        db.query(models.CartItem).filter(models.CartItem.user_id == order.user_id).delete()
        db.commit()
    except IntegrityError:
        db.rollback()
        order = db.query(models.Order).filter(models.Order.id == payload.order_id, models.Order.user_id == current_user.id).first()
        if order and order.payment_submitted_at is not None:
            return payment_submission_response(order)
        raise HTTPException(status_code=409, detail="Unable to confirm this order. Please try again.")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("wallet order confirmation failed order_id=%s user_id=%s", payload.order_id, current_user.id)
        raise HTTPException(status_code=500, detail="Unable to place this order. Please try again.")

    logger.info("wallet-only order confirmed order_id=%s user_id=%s", order.id, current_user.id)
    return payment_submission_response(order)


# ---- admin endpoints --------------------------------------------------------------------------------------
@app.get("/admin/referral-config")
def admin_get_referral_config(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return serialize_referral_config(get_referral_config(db))


@app.put("/admin/referral-config")
def admin_update_referral_config(
    payload: schemas.ReferralConfigUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    """Changes apply to referrals credited from now on. Rewards already credited keep the amount they were
    credited with (it is stored on each referral), so no existing record is silently modified."""
    if payload.enabled and payload.reward_amount <= 0:
        raise HTTPException(status_code=400, detail="Set a reward amount above ₹0 before turning the programme on.")
    config = set_referral_config(db, payload)
    logger.info(
        "admin updated referral config admin_id=%s enabled=%s reward_paise=%s",
        current_user.id,
        config["enabled"],
        config["reward_paise"],
    )
    return serialize_referral_config(config)


def serialize_admin_referral(referral, referrer, referred, order, reward_txn_ref) -> dict:
    return {
        "id": referral.id,
        "status": referral.status,
        "status_label": referral_status_label(referral.status),
        "referrer": {"id": referrer.id, "username": referrer.username, "code": referral.referral_code},
        "referred": {"id": referred.id, "username": referred.username},
        "order": (
            {
                "id": order.id,
                "ref": f"BP{order.id}",
                "status": order.status,
                "payment_status": order.payment_status,
                "amount": float(order.total_amount or 0),
            }
            if order
            else None
        ),
        "reward_amount": paise_to_rupees(referral.reward_paise) if referral.reward_paise is not None else None,
        "created_at": iso_utc(referral.created_at),
        "credited_at": iso_utc(referral.credited_at),
        "reversed_at": iso_utc(referral.reversed_at),
        "review_note": referral.review_note,
        "reviewed_by": referral.reviewed_by,
        "wallet_txn_ref": reward_txn_ref,
    }


def load_admin_referral_rows(db: Session, referrals: list) -> list[dict]:
    if not referrals:
        return []
    user_ids = {referral.referrer_user_id for referral in referrals} | {referral.referred_user_id for referral in referrals}
    users = {user.id: user for user in db.query(models.User).filter(models.User.id.in_(user_ids)).all()}
    order_ids = {referral.qualifying_order_id for referral in referrals if referral.qualifying_order_id}
    orders = {order.id: order for order in db.query(models.Order).filter(models.Order.id.in_(order_ids)).all()} if order_ids else {}
    # Referrals that have not got a qualifying order yet show the referred user's most recent order instead.
    latest_order_by_user = {}
    missing_users = [r.referred_user_id for r in referrals if not r.qualifying_order_id]
    if missing_users:
        for order in db.query(models.Order).filter(models.Order.user_id.in_(missing_users)).order_by(models.Order.id.asc()).all():
            latest_order_by_user[order.user_id] = order
    reward_refs = {
        txn.referral_id: txn.txn_ref
        for txn in db.query(models.WalletTransaction)
        .filter(
            models.WalletTransaction.referral_id.in_([referral.id for referral in referrals]),
            models.WalletTransaction.type == "referral_reward",
        )
        .all()
    }
    rows = []
    for referral in referrals:
        order = orders.get(referral.qualifying_order_id) or latest_order_by_user.get(referral.referred_user_id)
        rows.append(
            serialize_admin_referral(
                referral,
                users[referral.referrer_user_id],
                users[referral.referred_user_id],
                order,
                reward_refs.get(referral.id),
            )
        )
    return rows


@app.get("/admin/referrals")
def admin_referrals(
    status: str = Query("all"),
    q: str | None = Query(None, max_length=60),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    if status != "all" and status not in ("pending", "eligible", "rewarded", "rejected", "reversed"):
        raise HTTPException(status_code=400, detail="Unknown referral status.")
    referrer = aliased(models.User)
    referred = aliased(models.User)
    query = (
        db.query(models.Referral)
        .join(referrer, referrer.id == models.Referral.referrer_user_id)
        .join(referred, referred.id == models.Referral.referred_user_id)
    )
    if status != "all":
        query = query.filter(models.Referral.status == status)
    term = (q or "").strip()
    if term:
        lowered = term.lower()
        query = query.filter(
            or_(
                func.lower(referrer.username).contains(lowered, autoescape=True),
                func.lower(referred.username).contains(lowered, autoescape=True),
                models.Referral.referral_code == term.upper(),
            )
        )
    total = query.count()
    referrals = (
        query.order_by(models.Referral.created_at.desc(), models.Referral.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    counts = dict(db.query(models.Referral.status, func.count(models.Referral.id)).group_by(models.Referral.status).all())
    credited = (
        db.query(func.coalesce(func.sum(models.Referral.reward_paise), 0)).filter(models.Referral.status == "rewarded").scalar() or 0
    )
    return {
        "items": load_admin_referral_rows(db, referrals),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),
        "counts": {name: counts.get(name, 0) for name in ("pending", "eligible", "rewarded", "rejected", "reversed")},
        "total_credited": paise_to_rupees(credited),
        "config": serialize_referral_config(get_referral_config(db)),
    }


@app.post("/admin/referrals/{referral_id}/review")
def admin_review_referral(
    referral_id: int,
    payload: schemas.ReferralReviewRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    """The only manual way to change a referral. Every action needs a reason and leaves an audit trail
    (who, when, why) on the referral and, for money, a ledger transaction. Balances cannot be edited directly."""
    referral = db.query(models.Referral).filter(models.Referral.id == referral_id).first()
    if referral is None:
        raise HTTPException(status_code=404, detail="Referral not found.")
    try:
        if payload.action == "reverse":
            reverse_referral_reward(db, referral_id, current_user, payload.reason)
        elif payload.action == "reject":
            now = now_utc()
            updated = (
                db.query(models.Referral)
                .filter(models.Referral.id == referral_id, models.Referral.status.in_(("pending", "eligible")))
                .update(
                    {"status": "rejected", "review_note": payload.reason, "reviewed_by": current_user.username, "resolved_at": now},
                    synchronize_session=False,
                )
            )
            if updated != 1:
                raise HTTPException(status_code=409, detail="Only a pending or eligible referral can be rejected.")
        else:
            reward = get_referral_config(db)["reward_paise"]
            if reward <= 0:
                raise HTTPException(status_code=400, detail="Set a reward amount in the referral settings first.")
            order_id = referral.qualifying_order_id
            if not order_id:
                qualifying = (
                    db.query(models.Order.id)
                    .filter(models.Order.user_id == referral.referred_user_id, models.Order.status.in_(PAYMENT_APPROVED_STATUSES))
                    .order_by(models.Order.id.asc())
                    .first()
                )
                order_id = qualifying[0] if qualifying else None
            if not order_id:
                raise HTTPException(status_code=400, detail="This referral has no approved order yet, so it can't be credited.")
            if not credit_referral_reward(
                db, referral_id, order_id, reward, from_statuses=("pending", "eligible", "rejected"), admin=current_user, note=payload.reason
            ):
                raise HTTPException(status_code=409, detail="This referral can't be credited from its current status.")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("referral review failed admin_id=%s referral_id=%s", current_user.id, referral_id)
        raise HTTPException(status_code=500, detail="Unable to update this referral.")

    db.expire_all()
    updated_referral = db.query(models.Referral).filter(models.Referral.id == referral_id).first()
    logger.info("admin reviewed referral admin_id=%s referral_id=%s action=%s", current_user.id, referral_id, payload.action)
    return load_admin_referral_rows(db, [updated_referral])[0]


@app.get("/admin/orders")
def admin_orders(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    orders = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.items).joinedload(models.OrderItem.upload),
            joinedload(models.Order.user),
            joinedload(models.Order.batch),
        )
        .order_by(models.Order.created_at.desc())
        .all()
    )
    return [serialize_order(order, include_user=True) for order in orders]


MANAGER_STATUS_MAP = {
    "order_confirmed": "approved",
    "printing_started": "printing",
    "printing_completed": "printing_completed",
    "binding_packaging": "binding_packaging",
    "ready_for_delivery": "ready_for_delivery",
    "out_for_delivery": "out_for_delivery",
    "delivered": "delivered",
}


@app.get("/manager/orders")
def manager_orders(
    status: str | None = Query(None),
    query: str | None = Query(None, max_length=120),
    batch_id: str | None = Query(None, max_length=20),
    delivery_priority: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_manager_user),
):
    """Paid operational orders only, with a deliberately non-financial payload."""
    orders_query = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.user),
            joinedload(models.Order.batch),
        )
        .filter(models.Order.status.in_(PAYMENT_APPROVED_STATUSES))
        .filter(models.Order.status != "delivered")
    )
    if status:
        normalized_status = MANAGER_STATUS_MAP.get(status, status)
        if normalized_status not in PAYMENT_APPROVED_STATUSES:
            raise HTTPException(status_code=422, detail="Invalid operational status filter.")
        orders_query = orders_query.filter(models.Order.status == normalized_status)
    if query and query.strip():
        term = f"%{query.strip()}%"
        orders_query = orders_query.filter(or_(
            cast(models.Order.id, String).ilike(term),
            models.Order.user_name.ilike(term),
            models.Order.contact_number.ilike(term),
        ))
    if batch_id == "unbatched":
        orders_query = orders_query.filter(models.Order.batch_ref_id.is_(None))
    elif batch_id:
        if not batch_id.isdigit() or int(batch_id) < 1:
            raise HTTPException(status_code=422, detail="Invalid batch filter.")
        orders_query = orders_query.filter(models.Order.batch_ref_id == int(batch_id))
    if delivery_priority:
        if delivery_priority not in {"standard", "faster", "fastest"}:
            raise HTTPException(status_code=422, detail="Invalid delivery priority filter.")
        orders_query = orders_query.join(models.OrderItem).filter(models.OrderItem.delivery_speed == delivery_priority).distinct()
    orders = orders_query.order_by(models.Order.created_at.desc()).all()
    return [serialize_delivery_order(order) for order in orders]


@app.put("/manager/orders/{order_id}/status")
def update_manager_order_status(
    order_id: int,
    payload: schemas.ManagerOrderStatusUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_manager_user),
):
    order = (
        db.query(models.Order)
        .options(joinedload(models.Order.items).joinedload(models.OrderItem.upload))
        .filter(models.Order.id == order_id, models.Order.status != "delivered")
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in PAYMENT_APPROVED_STATUSES:
        raise HTTPException(status_code=409, detail="Only paid orders can be updated by operations.")

    next_status = MANAGER_STATUS_MAP[payload.status]
    previous_status = order.status
    if previous_status == next_status:
        return {"message": "Order status is already up to date", "status": order.status}

    now = now_utc()
    order.status = next_status
    if next_status == "printing" and not order.printing_started_at:
        order.printing_started_at = now
    elif next_status == "ready_for_delivery" and not order.delivery_ready_at:
        order.delivery_ready_at = now
    elif next_status == "delivered":
        order.delivered_at = now
        evaluate_referral_reward(db, order)

    db.add(models.PaymentDecisionEvent(
        order_id=order.id,
        actor_id=current_user.id,
        actor_username=current_user.username,
        actor_role=current_user.role,
        event="operational_status",
        previous_status=previous_status,
        new_status=next_status,
        notes=payload.note,
    ))
    db.commit()
    logger.info("manager updated operational status user_id=%s order_id=%s status=%s", current_user.id, order.id, next_status)
    return {"message": "Order status updated", "status": next_status}


@app.get("/delivery/orders")
def delivery_orders(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_delivery_user),
):
    orders = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.items).joinedload(models.OrderItem.upload),
            joinedload(models.Order.user),
            joinedload(models.Order.batch),
        )
        .filter(models.Order.status == "ready_for_delivery")
        .order_by(models.Order.created_at.desc())
        .all()
    )
    return [serialize_delivery_order(order) for order in orders]

@app.put("/delivery/orders/{order_id}/delivered")
def mark_delivery_order_delivered(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_delivery_user),
):
    order = (
        db.query(models.Order)
        .options(joinedload(models.Order.items).joinedload(models.OrderItem.upload))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if order.status == "delivered":
        return {"message": "Order marked delivered"}

    if order.status != "ready_for_delivery":
        raise HTTPException(status_code=409, detail="Order is not ready for delivery")

    order.delivered_at = datetime.now(timezone.utc)
    order.status = "delivered"
    # Fulfilment completion must not overwrite the independently confirmed payment state.
    order.payment_status = "paid"
    db.add(models.PaymentDecisionEvent(
        order_id=order.id, actor_id=current_user.id, actor_username=current_user.username,
        actor_role=current_user.role, event="delivered", previous_status="ready_for_delivery",
        new_status="delivered",
    ))
    evaluate_referral_reward(db, order)
    db.commit()
    logger.info(
        "delivery order marked delivered user_id=%s role=%s order_id=%s",
        current_user.id,
        current_user.role,
        order_id,
    )
    return {"message": "Order marked delivered"}

@app.get("/admin/support-threads")
def admin_support_threads(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    threads = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages), joinedload(models.SupportThread.user))
        .order_by(models.SupportThread.updated_at.desc())
        .all()
    )
    return [serialize_support_thread(thread, include_user=True) for thread in threads]


@app.post("/admin/support-threads/{thread_id}/reply")
def admin_reply_support_thread(
    thread_id: int,
    payload: schemas.SupportMessageCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages), joinedload(models.SupportThread.user))
        .filter(models.SupportThread.id == thread_id)
        .first()
    )
    if not thread:
        raise HTTPException(status_code=404, detail="Support thread not found")

    thread.status = "answered"
    thread.updated_at = datetime.now(timezone.utc)
    db.add(
        models.SupportMessage(
            thread_id=thread.id,
            user_id=current_user.id,
            sender_role="admin",
            message=payload.message.strip(),
        )
    )
    db.commit()
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages), joinedload(models.SupportThread.user))
        .filter(models.SupportThread.id == thread.id)
        .first()
    )
    logger.info("admin replied support thread admin_id=%s thread_id=%s", current_user.id, thread.id)
    return serialize_support_thread(thread, include_user=True)


@app.get("/admin/support-threads/{thread_id}/messages")
def admin_support_thread_messages(
    thread_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    thread = (
        db.query(models.SupportThread)
        .options(joinedload(models.SupportThread.messages))
        .filter(models.SupportThread.id == thread_id)
        .first()
    )
    if not thread:
        raise HTTPException(status_code=404, detail="Support thread not found")

    return [
        {
            "id": message.id,
            "sender_role": message.sender_role,
            "message": message.message,
            "created_at": message.created_at.isoformat() if message.created_at else None,
        }
        for message in sorted(thread.messages, key=lambda item: item.created_at or datetime.min)
    ]


@app.post("/admin/support-threads/{thread_id}/messages")
def admin_add_support_thread_message(
    thread_id: int,
    payload: schemas.SupportMessageCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return admin_reply_support_thread(
        thread_id=thread_id,
        payload=payload,
        db=db,
        current_user=current_user,
    )


@app.get("/admin/analytics")
def admin_analytics(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    total_orders = db.query(func.count(models.Order.id)).scalar() or 0
    pending_orders = db.query(func.count(models.Order.id)).filter(models.Order.status == "pending_verification").scalar() or 0
    printing_orders = db.query(func.count(models.Order.id)).filter(models.Order.status == "printing").scalar() or 0
    completed_orders = db.query(func.count(models.Order.id)).filter(models.Order.status == "delivered").scalar() or 0
    total_revenue = (
        db.query(func.coalesce(func.sum(models.Order.total_amount), 0))
        .filter(models.Order.status.in_(["approved", "printing", "delivered"]))
        .scalar()
        or 0
    )
    total_vendor_cost = (
        db.query(func.coalesce(func.sum(models.Order.vendor_total_cost), 0))
        .filter(models.Order.status.in_(["approved", "printing", "delivered"]))
        .scalar()
        or 0
    )
    total_profit = (
        db.query(func.coalesce(func.sum(models.Order.profit), 0))
        .filter(models.Order.status.in_(["approved", "printing", "delivered"]))
        .scalar()
        or 0
    )
    revenue_offset = float(get_setting_value(db, "revenue_offset", "0") or 0)
    return {
        "total_orders": int(total_orders),
        "pending_orders": int(pending_orders),
        "printing_orders": int(printing_orders),
        "completed_orders": int(completed_orders),
        "total_revenue": max(float(total_revenue) - revenue_offset, 0.0),
        "total_vendor_cost": float(total_vendor_cost),
        "total_profit": float(total_profit),
    }


@app.get("/admin/dashboard")
def admin_dashboard(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return admin_analytics(db=db, current_user=current_user)


@app.post("/admin/dashboard/reset-revenue")
def admin_reset_revenue(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    gross_revenue = (
        db.query(func.coalesce(func.sum(models.Order.total_amount), 0))
        .filter(models.Order.status.in_(["approved", "printing", "delivered"]))
        .scalar()
        or 0
    )
    set_setting_value(db, "revenue_offset", str(float(gross_revenue)))
    logger.info("admin reset revenue admin_id=%s gross_revenue=%s", current_user.id, gross_revenue)
    return {"message": "Revenue reset", "total_revenue": 0.0}


@app.put("/admin/orders/{order_id}/status")
def update_order_status(
    order_id: int,
    status: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    status = LEGACY_ORDER_STATUS_ALIASES.get(status, status)
    if status not in VALID_ORDER_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid order status")

    # Approve/reject go through the single payment-verification path (atomic, audited, one final decision).
    if status in ("approved", "rejected"):
        record_payment_decision(db, order_id, status, current_user, require_submitted=False)
        return {"message": "Order status updated"}

    order = (
        db.query(models.Order)
        .options(joinedload(models.Order.items).joinedload(models.OrderItem.upload))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    order.status = status
    order.payment_status = status
    if status == "printing":
        order.verification_notes = "Order moved to printing"
    elif status == "delivered":
        order.verification_notes = "Order delivered"
        evaluate_referral_reward(db, order)
    db.commit()
    logger.info(
        "admin updated order status admin_id=%s order_id=%s status=%s",
        current_user.id,
        order_id,
        status,
    )
    return {"message": "Order status updated"}


@app.put("/admin/update-order-status/{order_id}")
def update_order_status_legacy(
    order_id: int,
    status: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    return update_order_status(order_id=order_id, status=status, db=db, current_user=current_user)


@app.delete("/admin/order-items/{item_id}/file")
def delete_order_item_file(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    item = (
        db.query(models.OrderItem)
        .options(joinedload(models.OrderItem.upload))
        .filter(models.OrderItem.id == item_id)
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Order item not found")

    if not item.stored_filename:
        raise HTTPException(status_code=404, detail="Uploaded file not found")

    file_path = UPLOAD_DIR / item.stored_filename
    if file_path.exists():
        try:
            file_path.unlink()
        except OSError:
            logger.warning("failed to delete uploaded file item_id=%s path=%s", item.id, file_path)
            raise HTTPException(status_code=500, detail="Unable to delete uploaded file")

    item.stored_filename = None
    if item.upload:
        item.upload.stored_filename = None
        item.upload.file_path = None

    db.commit()
    logger.info("admin deleted uploaded file admin_id=%s item_id=%s", current_user.id, item.id)
    return {"message": "Uploaded file deleted"}


def excel_column_name(index: int) -> str:
    name = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def build_minimal_xlsx_buffer(headers: list[str], rows: list[list[object]]) -> BytesIO:
    def cell_xml(value: object, row_index: int, column_index: int) -> str:
        cell_ref = f"{excel_column_name(column_index)}{row_index}"
        if value is None:
            return f'<c r="{cell_ref}"/>'
        if isinstance(value, bool):
            return f'<c r="{cell_ref}" t="b"><v>{1 if value else 0}</v></c>'
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{cell_ref}"><v>{value}</v></c>'
        text = escape(str(value), {'"': "&quot;"})
        return f'<c r="{cell_ref}" t="inlineStr"><is><t>{text}</t></is></c>'

    sheet_rows = []
    for row_index, row in enumerate([headers, *rows], start=1):
        cells = "".join(
            cell_xml(value, row_index, column_index)
            for column_index, value in enumerate(row, start=1)
        )
        sheet_rows.append(f'<row r="{row_index}">{cells}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        '</worksheet>'
    )

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Export" sheetId="1" r:id="rId1"/></sheets>'
            '</workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>',
        )
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    buffer.seek(0)
    return buffer


def build_excel_response(filename: str, headers: list[str], rows: list[list[object]]):
    download_name = Path(filename).name
    if Workbook is None:
        buffer = build_minimal_xlsx_buffer(headers, rows)
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Export"
        sheet.append(headers)
        for row in rows:
            sheet.append(row)

        buffer = BytesIO()
        workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{download_name}"; '
                f"filename*=UTF-8''{quote(download_name)}"
            )
        },
    )


@app.get("/admin/payment-verification-excel")
def admin_payment_verification_excel(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items), joinedload(models.Order.user))
        .filter(or_(models.Order.utr.is_not(None), models.Order.utr_number.is_not(None)))
        .order_by(models.Order.created_at.desc())
        .all()
    )
    rows = []
    for order in orders:
        custom_files = [order_item_file_name(item) for item in order.items if is_custom_pdf_item(item)]
        item_details = "; ".join(
            f"{'Custom PDF' if is_custom_pdf_item(item) else 'Book'}: {order_item_file_name(item) if is_custom_pdf_item(item) else item.item_name or 'Unnamed item'} x{item.quantity}"
            for item in order.items
        )
        rows.append([
            order.user_name or (order.user.username if order.user else ""),
            order.phone_number or order.contact_number,
            round(float(order.amount or order.total_amount or 0)),
            order.utr_number or order.utr or "",
            order.transaction_id or "",
            order.payment_status or order.status,
            item_details,
            "; ".join(custom_files),
            order.id,
            round(float(order.total_amount or 0), 2),
            round(float(order.vendor_total_cost), 2) if order.vendor_total_cost is not None else "",
            round(float(order.profit), 2) if order.profit is not None else "",
            (order.payment_submitted_at or order.created_at).strftime("%Y-%m-%d %H:%M") if (order.payment_submitted_at or order.created_at) else "",
        ])

    logger.info("admin exported payment verification excel admin_id=%s rows=%s", current_user.id, len(rows))
    return build_excel_response(
        "payment-verification.xlsx",
        ["Name", "Phone", "Amount", "UTR", "Transaction ID", "Status", "Items", "Custom PDF File Names", "Order ID", "Customer Total", "Vendor Total", "Profit", "Date"],
        rows,
    )

@app.get("/admin/printing-excel")
def admin_printing_excel(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items), joinedload(models.Order.user))
        .filter(models.Order.status.in_(["approved", "printing"]))
        .order_by(models.Order.created_at.desc())
        .all()
    )
    rows = []
    for order in orders:
        custom_files = [order_item_file_name(item) for item in order.items if is_custom_pdf_item(item)]
        details = "; ".join(
            f"{'Custom PDF' if is_custom_pdf_item(item) else 'Book'}: {order_item_file_name(item) if is_custom_pdf_item(item) else item.item_name or 'Unnamed item'} x{item.quantity} ({item.mode or '-'}, {item.print_type or '-'})"
            for item in order.items
        )
        rows.append([
            order.user_name or (order.user.username if order.user else ""),
            order.hostel or order.hostel_name or "",
            order.delivery_type,
            details,
            "; ".join(custom_files),
            order.id,
            round(float(order.total_amount or 0), 2),
            round(float(order.vendor_total_cost), 2) if order.vendor_total_cost is not None else "",
            round(float(order.profit), 2) if order.profit is not None else "",
        ])

    logger.info("admin exported printing excel admin_id=%s rows=%s", current_user.id, len(rows))
    return build_excel_response(
        "printing-queue.xlsx",
        ["Name", "Hostel", "Delivery Type", "Order Details", "Custom PDF File Names", "Order ID", "Customer Total", "Vendor Total", "Profit"],
        rows,
    )

@app.get("/admin/print-summary")
def admin_print_summary(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    summary = (
        get_pending_print_queue_query(db)
        .with_entities(
            models.OrderItem.item_name.label("item_name"),
            models.OrderItem.mode.label("mode"),
            models.OrderItem.print_type.label("print_type"),
            func.sum(models.OrderItem.quantity).label("quantity"),
        )
        .group_by(
            models.OrderItem.item_name,
            models.OrderItem.mode,
            models.OrderItem.print_type,
        )
        .order_by(models.OrderItem.item_name.asc())
        .all()
    )

    logger.info("admin viewed print summary admin_id=%s groups=%s", current_user.id, len(summary))
    return [
        {
            "item_name": row.item_name or "Unnamed item",
            "mode": row.mode,
            "print_type": row.print_type,
            "quantity": int(row.quantity or 0),
        }
        for row in summary
    ]


@app.get("/admin/print-queue")
def admin_print_queue(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    summary = admin_print_summary(db=db, current_user=current_user)
    return [
        {
            **item,
            "group_id": encode_print_group_id(item["item_name"], item["mode"], item["print_type"]),
        }
        for item in summary
    ]


@app.post("/admin/print-complete")
def admin_print_complete(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    pending_item_ids = [
        item.id for item in get_pending_print_queue_query(db).all()
    ]

    updated_count = 0
    if pending_item_ids:
        updated_count = (
            db.query(models.OrderItem)
            .filter(models.OrderItem.id.in_(pending_item_ids))
            .update({"printed": True}, synchronize_session=False)
        )
    db.commit()
    logger.info("admin completed print queue admin_id=%s updated_count=%s", current_user.id, updated_count)
    return {"message": "Print queue marked completed", "updated_count": updated_count}


@app.post("/admin/print-queue/start")
def admin_print_queue_start(
    payload: schemas.PrintQueueAction,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    queue_items = apply_print_queue_filters(
        get_pending_print_queue_query(db),
        payload.item_name,
        payload.mode,
        payload.print_type,
    ).all()
    if not queue_items:
        raise HTTPException(status_code=404, detail="Print queue item not found")

    order_ids = {item.order_id for item in queue_items}
    (
        db.query(models.Order)
        .filter(models.Order.id.in_(order_ids))
        .update({"status": "printing"}, synchronize_session=False)
    )
    db.commit()
    logger.info("admin started print queue admin_id=%s item=%s orders=%s", current_user.id, payload.item_name, len(order_ids))
    return {"message": "Printing started"}


@app.post("/admin/start-print/{group_id}")
def admin_start_print_by_group(
    group_id: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    item_name, mode, print_type = decode_print_group_id(group_id)
    payload = schemas.PrintQueueAction(item_name=item_name, mode=mode, print_type=print_type)
    return admin_print_queue_start(payload=payload, db=db, current_user=current_user)


@app.post("/admin/print-queue/complete")
def admin_print_queue_complete(
    payload: schemas.PrintQueueAction,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    queue_items = apply_print_queue_filters(
        get_pending_print_queue_query(db),
        payload.item_name,
        payload.mode,
        payload.print_type,
    ).all()
    if not queue_items:
        raise HTTPException(status_code=404, detail="Print queue item not found")

    item_ids = [item.id for item in queue_items]
    (
        db.query(models.OrderItem)
        .filter(models.OrderItem.id.in_(item_ids))
        .update({"printed": True}, synchronize_session=False)
    )
    db.commit()
    logger.info("admin completed print queue group admin_id=%s item=%s count=%s", current_user.id, payload.item_name, len(item_ids))
    return {"message": "Queue item marked printed"}


@app.post("/admin/mark-printed/{group_id}")
def admin_mark_printed_by_group(
    group_id: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    item_name, mode, print_type = decode_print_group_id(group_id)
    payload = schemas.PrintQueueAction(item_name=item_name, mode=mode, print_type=print_type)
    return admin_print_queue_complete(payload=payload, db=db, current_user=current_user)


# -----------------------------------------------
# BATCH MANAGEMENT ENDPOINTS
# -----------------------------------------------

def serialize_batch(batch: models.PrintBatch):
    return {
        "id": batch.id,
        "batch_id": batch.batch_id,
        "status": batch.status,
        "total_orders": batch.total_orders,
        "total_revenue": batch.total_revenue,
        "total_vendor_cost": batch.total_vendor_cost,
        "total_profit": batch.total_profit,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "printing_started_at": batch.printing_started_at.isoformat() if batch.printing_started_at else None,
        "delivery_ready_at": batch.delivery_ready_at.isoformat() if batch.delivery_ready_at else None,
    }


def serialize_manager_batch(batch: models.PrintBatch):
    return {
        "id": batch.id,
        "batch_id": batch.batch_id,
        "status": batch.status,
        "total_orders": batch.total_orders,
        "created_at": iso_utc(batch.created_at),
        "printing_started_at": iso_utc(batch.printing_started_at),
        "delivery_ready_at": iso_utc(batch.delivery_ready_at),
    }


@app.post("/admin/batches")
def create_batch(
    payload: schemas.BatchCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    order_ids = payload.order_ids

    if not order_ids:
        raise HTTPException(status_code=400, detail="At least one order is required")

    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items))
        .filter(models.Order.id.in_(order_ids), models.Order.status == "approved", models.Order.batch_ref_id.is_(None))
        .all()
    )
    if len(orders) != len(set(order_ids)):
        raise HTTPException(status_code=409, detail="One or more selected orders are no longer available for batching")

    now = datetime.now(timezone.utc)
    year = now.strftime("%Y")
    last_batch = (
        db.query(models.PrintBatch)
        .filter(models.PrintBatch.batch_id.like(f"BATCH-{year}-%"))
        .order_by(models.PrintBatch.id.desc())
        .first()
    )
    if last_batch:
        try:
            last_seq = int(last_batch.batch_id.rsplit("-", 1)[-1])
        except (ValueError, IndexError):
            last_seq = 0
    else:
        last_seq = 0

    batch_id_str = f"BATCH-{year}-{last_seq + 1:03d}"
    total_revenue = sum(o.total_amount or o.amount or 0 for o in orders)
    total_vendor_cost = sum_nullable(o.vendor_total_cost for o in orders)
    total_profit = sum_nullable(o.profit for o in orders)

    batch = models.PrintBatch(
        batch_id=batch_id_str,
        status="created",
        total_orders=len(orders),
        total_revenue=total_revenue,
        total_vendor_cost=total_vendor_cost,
        total_profit=total_profit,
        created_at=now,
    )
    db.add(batch)
    db.flush()

    for order in orders:
        order.batch_ref_id = batch.id
        order.status = "batched"
        order.payment_status = "paid"

    db.commit()
    db.refresh(batch)
    logger.info("admin created batch admin_id=%s batch_id=%s orders=%s", current_user.id, batch_id_str, len(orders))
    return serialize_batch(batch)


@app.post("/manager/batches")
def manager_create_batch(
    payload: schemas.BatchCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_manager_user),
):
    # The same transactional batch implementation is used for Admin and Manager.
    batch = create_batch(payload=payload, db=db, current_user=current_user)
    return {key: value for key, value in batch.items() if key not in {"total_revenue", "total_vendor_cost", "total_profit"}}


@app.get("/admin/batches")
def list_batches(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batches = db.query(models.PrintBatch).order_by(models.PrintBatch.created_at.desc()).all()
    return [serialize_batch(b) for b in batches]


@app.get("/manager/batches")
def manager_list_batches(
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user),
):
    batches = db.query(models.PrintBatch).order_by(models.PrintBatch.created_at.desc()).all()
    return [serialize_manager_batch(batch) for batch in batches]


@app.get("/manager/batches/{batch_id}")
def manager_batch_detail(
    batch_id: int,
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items).joinedload(models.OrderItem.book), joinedload(models.Order.batch))
        .filter(models.Order.batch_ref_id == batch.id, models.Order.status != "delivered")
        .order_by(models.Order.created_at.asc()).all()
    )
    return {**serialize_manager_batch(batch), "orders": [serialize_delivery_order(order) for order in orders]}


def manager_batch_export_rows(batch: models.PrintBatch, db: Session, delivery: bool):
    orders = (
        db.query(models.Order).options(joinedload(models.Order.items))
        .filter(models.Order.batch_ref_id == batch.id, models.Order.status != "delivered").all()
    )
    if delivery:
        headers = ["Batch ID", "Order ID", "Customer", "Phone", "Hostel / Location", "Delivery Type", "Packages", "Status"]
        rows = [[batch.batch_id, order.id, order.user_name or "", order.contact_number or "", order.hostel or order.hostel_name or "", order.delivery_type, sum(item.quantity or 0 for item in order.items), order.status] for order in orders]
    else:
        headers = ["Batch ID", "Order ID", "Customer", "Book / File", "Quantity", "Mode", "Print Type", "Delivery Speed", "Pages"]
        rows = [[batch.batch_id, order.id, order.user_name or "", item.item_name or item.original_filename or "Custom PDF", item.quantity, item.mode or "", item.print_type or "", item.delivery_speed or "standard", item.total_pages or ""] for order in orders for item in order.items]
    return headers, rows


@app.get("/manager/batches/{batch_id}/printing-excel")
def manager_batch_printing_excel(batch_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user)):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    headers, rows = manager_batch_export_rows(batch, db, delivery=False)
    return build_excel_response(f"{batch.batch_id}-printing.xlsx", headers, rows)


@app.get("/manager/batches/{batch_id}/delivery-excel")
def manager_batch_delivery_excel(batch_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user)):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    headers, rows = manager_batch_export_rows(batch, db, delivery=True)
    return build_excel_response(f"{batch.batch_id}-delivery.xlsx", headers, rows)


@app.get("/admin/batches/{batch_id}")
def get_batch_detail(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    orders = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.items).joinedload(models.OrderItem.upload),
            joinedload(models.Order.user),
        )
        .filter(models.Order.batch_ref_id == batch.id)
        .order_by(models.Order.created_at.asc())
        .all()
    )

    # Consolidated standard books
    consolidated = {}
    custom_items = []
    for order in orders:
        for item in order.items:
            if item.item_type == "pdf" or item.stored_filename:
                custom_items.append({
                    "order_id": order.id,
                    "user_name": order.user_name or (order.user.username if order.user else ""),
                    "item_name": item.item_name or item.original_filename or "Custom",
                    "original_filename": item.original_filename,
                    "total_pages": item.total_pages,
                    "mode": item.mode,
                    "print_type": item.print_type,
                    "quantity": item.quantity,
                    "stored_filename": item.stored_filename,
                    "customer_revenue": item.customer_total_price or item.total_price or item.calculated_price,
                    "vendor_cost": item.vendor_total_cost,
                    "profit": item.profit,
                })
            else:
                group_key = f"{item.item_name}|{item.mode or ''}|{item.print_type or ''}"
                if group_key not in consolidated:
                    consolidated[group_key] = {
                        "item_name": item.item_name or "Unnamed",
                        "mode": item.mode,
                        "print_type": item.print_type,
                        "total_quantity": 0,
                        "customer_revenue": 0.0,
                        "vendor_cost": 0.0,
                        "profit": 0.0,
                    }
                consolidated[group_key]["total_quantity"] += item.quantity
                consolidated[group_key]["customer_revenue"] += item.customer_total_price or item.total_price or item.calculated_price or 0
                consolidated[group_key]["vendor_cost"] = (
                    None
                    if consolidated[group_key]["vendor_cost"] is None or item.vendor_total_cost is None
                    else consolidated[group_key]["vendor_cost"] + item.vendor_total_cost
                )
                consolidated[group_key]["profit"] = (
                    None
                    if consolidated[group_key]["profit"] is None or item.profit is None
                    else consolidated[group_key]["profit"] + item.profit
                )

    return {
        **serialize_batch(batch),
        "orders": [serialize_order(o, include_user=True) for o in orders],
        "consolidated": list(consolidated.values()),
        "custom_items": custom_items,
    }


@app.post("/admin/batches/{batch_id}/start-printing")
def start_batch_printing(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    now = datetime.now(timezone.utc)
    batch.status = "printing"
    batch.printing_started_at = now

    orders = db.query(models.Order).filter(models.Order.batch_ref_id == batch.id).all()
    for order in orders:
        order.status = "printing"
        order.payment_status = "paid"
        order.printing_started_at = now

    db.commit()
    logger.info("admin started printing batch admin_id=%s batch_id=%s orders=%s", current_user.id, batch.batch_id, len(orders))
    return {"message": "Printing started", "batch_id": batch.batch_id}


@app.post("/admin/batches/{batch_id}/ready-for-delivery")
def batch_ready_for_delivery(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    now = datetime.now(timezone.utc)
    batch.status = "ready_for_delivery"
    batch.delivery_ready_at = now

    orders = db.query(models.Order).filter(models.Order.batch_ref_id == batch.id).all()
    for order in orders:
        order.status = "ready_for_delivery"
        order.payment_status = "paid"
        order.delivery_ready_at = now

    db.commit()
    logger.info("admin batch ready for delivery admin_id=%s batch_id=%s", current_user.id, batch.batch_id)
    return {"message": "Batch ready for delivery", "batch_id": batch.batch_id}


@app.post("/manager/batches/{batch_id}/start-printing")
def manager_start_batch_printing(batch_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user)):
    return start_batch_printing(batch_id=batch_id, db=db, current_user=current_user)


@app.post("/manager/batches/{batch_id}/ready-for-delivery")
def manager_batch_ready_for_delivery(batch_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_manager_user)):
    return batch_ready_for_delivery(batch_id=batch_id, db=db, current_user=current_user)


@app.post("/admin/orders/{order_id}/deliver")
def mark_order_delivered(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    order = db.query(models.Order).filter(models.Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    now = datetime.now(timezone.utc)
    order.status = "delivered"
    order.payment_status = "paid"
    order.delivered_at = now
    evaluate_referral_reward(db, order)
    db.commit()
    logger.info("admin marked delivered admin_id=%s order_id=%s", current_user.id, order_id)
    return {"message": "Order marked delivered"}


@app.get("/admin/batches/{batch_id}/printing-excel")
def batch_printing_excel(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items), joinedload(models.Order.user))
        .filter(models.Order.batch_ref_id == batch.id)
        .all()
    )

    standard_groups = {}
    custom_rows = []
    for order in orders:
        for item in order.items:
            if is_custom_pdf_item(item):
                file_name = order_item_file_name(item)
                custom_rows.append([
                    "Custom PDF",
                    file_name,
                    file_name,
                    item.total_pages or "",
                    item.mode or "-",
                    item.print_type or "-",
                    item.quantity,
                    order.user_name or (order.user.username if order.user else ""),
                    round(float(item.customer_total_price or item.total_price or item.calculated_price or 0), 2),
                    round(float(item.vendor_total_cost), 2) if item.vendor_total_cost is not None else "",
                    round(float(item.profit), 2) if item.profit is not None else "",
                    order.id,
                    order.status,
                    batch.batch_id,
                ])
                continue

            group_key = f"{item.item_name}|{item.mode or '-'}|{item.print_type or '-'}"
            if group_key not in standard_groups:
                standard_groups[group_key] = {
                    "name": item.item_name or "Unnamed",
                    "mode": item.mode or "-",
                    "print_type": item.print_type or "-",
                    "qty": 0,
                    "customer_amount": 0.0,
                    "vendor_cost": 0.0,
                    "profit": 0.0,
                }
            standard_groups[group_key]["qty"] += item.quantity
            standard_groups[group_key]["customer_amount"] += item.customer_total_price or item.total_price or item.calculated_price or 0
            standard_groups[group_key]["vendor_cost"] = (
                None
                if standard_groups[group_key]["vendor_cost"] is None or item.vendor_total_cost is None
                else standard_groups[group_key]["vendor_cost"] + item.vendor_total_cost
            )
            standard_groups[group_key]["profit"] = (
                None
                if standard_groups[group_key]["profit"] is None or item.profit is None
                else standard_groups[group_key]["profit"] + item.profit
            )

    standard_rows = [
        [
            "Book",
            group["name"],
            "",
            "",
            group["mode"],
            group["print_type"],
            group["qty"],
            "",
            round(float(group["customer_amount"] or 0), 2),
            round(float(group["vendor_cost"]), 2) if group["vendor_cost"] is not None else "",
            round(float(group["profit"]), 2) if group["profit"] is not None else "",
            "",
            "",
            batch.batch_id,
        ]
        for group in standard_groups.values()
    ]
    return build_excel_response(
        f"{batch.batch_id}-printing.xlsx",
        ["Item Type", "Book / File Name", "Original File Name", "Pages", "Mode", "Print Type", "Total Quantity", "Customer", "Customer Amount", "Vendor Cost", "Profit", "Order ID", "Order Status", "Batch ID"],
        [*standard_rows, *custom_rows],
    )

@app.get("/admin/batches/{batch_id}/delivery-excel")
def batch_delivery_excel(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    batch = db.query(models.PrintBatch).filter(models.PrintBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    orders = (
        db.query(models.Order)
        .options(joinedload(models.Order.items), joinedload(models.Order.user))
        .filter(models.Order.batch_ref_id == batch.id)
        .order_by(models.Order.user_name.asc())
        .all()
    )

    rows = []
    for order in orders:
        item_details = []
        item_types = []
        print_types = []
        custom_files = []
        for item in order.items:
            is_custom = is_custom_pdf_item(item)
            item_type = "Custom PDF" if is_custom else (item.item_type or "Book")
            item_name = order_item_file_name(item) if is_custom else (item.item_name or "Item")
            if is_custom:
                custom_files.append(item_name)
            mode = item.mode or "-"
            print_type = item.print_type or "-"
            item_details.append(f"{item_name} x{item.quantity} ({item_type}, {mode}, {print_type})")
            item_types.append(item_type)
            print_types.append(f"{mode} / {print_type}")

        rows.append([
            order.user_name or (order.user.username if order.user else ""),
            "; ".join(item_details),
            "; ".join(dict.fromkeys(item_types)) or "-",
            "; ".join(dict.fromkeys(custom_files)) or "-",
            "; ".join(dict.fromkeys(print_types)) or "-",
            order.hostel or order.hostel_name or "-",
            order.delivery_type or "-",
            order.contact_number or order.phone_number or "-",
            order.alternate_contact_number or "-",
            order.id,
            round(float(order.total_amount or 0), 2),
            round(float(order.vendor_total_cost), 2) if order.vendor_total_cost is not None else "",
            round(float(order.profit), 2) if order.profit is not None else "",
            batch.batch_id,
        ])

    return build_excel_response(
        f"{batch.batch_id}-delivery.xlsx",
        ["Name", "Items", "Item Type", "Custom PDF File Names", "Print / Mode", "Hostel", "Delivery Type", "Phone", "Alt Phone", "Order ID", "Customer Total", "Vendor Total", "Profit", "Batch ID"],
        rows,
    )

@app.get("/admin/delivered-history")
def admin_delivered_history(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_admin_user),
):
    orders = (
        db.query(models.Order)
        .options(
            joinedload(models.Order.items).joinedload(models.OrderItem.book),
            joinedload(models.Order.user),
        )
        .filter(models.Order.status == "delivered")
        .order_by(models.Order.delivered_at.desc().nulls_last(), models.Order.created_at.desc())
        .all()
    )
    return [serialize_order(order, include_user=True) for order in orders]
