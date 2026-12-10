import importlib
from io import BytesIO
import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PyPDF2 import PdfWriter
from xml.etree import ElementTree
from zipfile import ZipFile


XLSX_NAMESPACE = {"sheet": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_xlsx_rows(content: bytes):
    with ZipFile(BytesIO(content)) as archive:
        document = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))

    rows = []
    for row in document.findall(".//sheet:sheetData/sheet:row", XLSX_NAMESPACE):
        values = []
        for cell in row.findall("sheet:c", XLSX_NAMESPACE):
            inline_text = cell.find("sheet:is/sheet:t", XLSX_NAMESPACE)
            if inline_text is not None:
                values.append(inline_text.text or "")
                continue
            value = cell.find("sheet:v", XLSX_NAMESPACE)
            values.append(value.text if value is not None else "")
        rows.append(tuple(values))
    return rows


TEST_DB_PATH = Path(tempfile.gettempdir()) / "batprint_test.sqlite3"


@pytest.fixture(scope="session")
def app_module():
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()

    os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"
    os.environ["SECRET_KEY"] = "test-secret-key"
    os.environ["ALGORITHM"] = "HS256"
    os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"
    os.environ["WEBHOOK_SECRET"] = "test-webhook-secret"
    os.environ["FRONTEND_URL"] = "http://localhost:5173"
    os.environ["PAYMENT_UPI_ID"] = "testmerchant@ybl"

    for module_name in ["app.main", "app.models", "app.schemas", "app.database"]:
        sys.modules.pop(module_name, None)

    module = importlib.import_module("app.main")
    yield module

    module.get_engine().dispose()
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()


@pytest.fixture()
def reset_db(app_module):
    engine = app_module.get_engine()
    app_module.models.Base.metadata.drop_all(bind=engine)
    app_module.models.Base.metadata.create_all(bind=engine)
    app_module.sync_schema()
    app_module.seed_defaults()
    db = app_module.SessionLocal()
    try:
        app_module.seed_payment_settings(db)
    finally:
        db.close()


@pytest.fixture()
def client(app_module, reset_db):
    with TestClient(app_module.app) as test_client:
        yield test_client


def signup(client, username="testuser", password="Strongpass123!"):
    return client.post(
        "/signup",
        json={"username": username, "password": password},
    )


def login(client, username="testuser", password="Strongpass123!"):
    return client.post(
        "/login",
        data={"username": username, "password": password},
    )


def create_admin(app_module, username="adminuser", password="Strongpass123!"):
    db = app_module.SessionLocal()
    try:
        admin = app_module.models.User(
            username=username,
            password_hash=app_module.pwd_context.hash(password),
            role="admin",
        )
        db.add(admin)
        db.commit()
    finally:
        db.close()


def mock_book_preview_generation(monkeypatch, app_module):
    def generate(book_id, _pdf_bytes, total_pages):
        return [
            {
                "page_number": page_number,
                "preview_url": f"https://res.cloudinary.com/test/image/upload/batprint/book-{book_id}-page-{page_number}.webp",
                "preview_public_id": f"batprint/book-{book_id}-page-{page_number}",
            }
            for page_number in range(1, min(total_pages, app_module.BOOK_PREVIEW_MAX_PAGES) + 1)
        ]

    monkeypatch.setattr(app_module, "generate_book_preview_pages", generate)


def create_delivery_user(app_module, username="deliveryuser", password="Strongpass123!"):
    db = app_module.SessionLocal()
    try:
        delivery_user = app_module.models.User(
            username=username,
            password_hash=app_module.pwd_context.hash(password),
            role="manager",
        )
        db.add(delivery_user)
        db.commit()
    finally:
        db.close()


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def build_pdf_bytes(page_count=1):
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=200, height=200)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_health_check_returns_json_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database_ready"] is True
    assert isinstance(response.json()["pdf_upload_configured"], bool)


def test_signup_rejects_duplicate_username(client):
    first = signup(client)
    second = signup(client)

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["detail"] == "Username already exists"


def test_cart_order_creation_is_idempotent_without_header(client):
    signup(client, username="idembuyer")
    token = login(client, username="idembuyer").json()["access_token"]

    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    first_option = first_book["options"][0]
    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(token),
    )
    assert add_cart_response.status_code == 200

    payload = {
        "delivery_type": "hostel",
        "hostel_name": "Himalaya",
        "contact_number": "9876543210",
        "alternate_contact_number": "",
    }
    first = client.post("/orders", json=payload, headers=auth_headers(token))
    second = client.post("/orders", json=payload, headers=auth_headers(token))

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["order_id"] == first.json()["order_id"]


def test_coupon_applies_on_backend_and_decrements_usage(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    coupon_response = client.post(
        "/admin/coupons",
        json={
            "code": "WELCOME50",
            "discount_type": "fixed",
            "discount_value": 50,
            "usage_type": "limited",
            "max_uses": 1,
            "min_cart_value": 1,
            "status": "active",
        },
        headers=auth_headers(admin_token),
    )
    assert coupon_response.status_code == 200

    signup(client, username="couponbuyer")
    buyer_token = login(client, username="couponbuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(buyer_token)).json()[0]
    first_option = first_book["options"][0]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    cart_total = client.get("/cart", headers=auth_headers(buyer_token)).json()["total_amount"]

    apply_response = client.post(
        "/cart/coupon/apply",
        json={"code": "welcome50"},
        headers=auth_headers(buyer_token),
    )
    assert apply_response.status_code == 200
    assert apply_response.json()["discount"] == 50
    assert apply_response.json()["final_total"] == cart_total - 50

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
            "coupon_code": "WELCOME50",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    assert order_response.json()["total_amount"] == cart_total - 50
    assert order_response.json()["coupon_discount"] == 50

    coupons = client.get("/admin/coupons", headers=auth_headers(admin_token)).json()
    coupon = next(item for item in coupons if item["code"] == "WELCOME50")
    assert coupon["total_uses"] == 1
    assert coupon["remaining_uses"] == 0
    assert coupon["status"] == "expired"
    assert coupon["total_discount_given"] == 50

    signup(client, username="couponbuyer2")
    second_token = login(client, username="couponbuyer2").json()["access_token"]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(second_token),
    )
    expired_response = client.post(
        "/cart/coupon/apply",
        json={"code": "WELCOME50"},
        headers=auth_headers(second_token),
    )
    assert expired_response.status_code == 400
    assert expired_response.json()["detail"] == "Coupon has expired."


def test_deleted_coupon_and_already_used_coupon_are_rejected(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    coupon = client.post(
        "/admin/coupons",
        json={
            "code": "ONCE20",
            "discount_type": "fixed",
            "discount_value": 20,
            "usage_type": "unlimited",
            "min_cart_value": 1,
            "status": "active",
        },
        headers=auth_headers(admin_token),
    ).json()

    signup(client, username="oncebuyer")
    token = login(client, username="oncebuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    first_option = first_book["options"][0]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(token),
    )
    assert client.post("/cart/coupon/apply", json={"code": "ONCE20"}, headers=auth_headers(token)).status_code == 200
    assert client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
            "coupon_code": "ONCE20",
        },
        headers=auth_headers(token),
    ).status_code == 200

    already_used_response = client.post(
        "/cart/coupon/apply",
        json={"code": "ONCE20"},
        headers=auth_headers(token),
    )
    assert already_used_response.status_code == 400
    assert already_used_response.json()["detail"] == "You have already used this coupon."

    delete_response = client.delete(f"/admin/coupons/{coupon['id']}", headers=auth_headers(admin_token))
    assert delete_response.status_code == 200
    assert delete_response.json()["status"] == "deleted"

    signup(client, username="deletedcouponbuyer")
    deleted_token = login(client, username="deletedcouponbuyer").json()["access_token"]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(deleted_token),
    )
    deleted_response = client.post(
        "/cart/coupon/apply",
        json={"code": "ONCE20"},
        headers=auth_headers(deleted_token),
    )
    assert deleted_response.status_code == 404
    assert deleted_response.json()["detail"] == "Coupon does not exist."


def test_coupon_minimum_cart_value_error_includes_required_amount(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    assert client.post(
        "/admin/coupons",
        json={
            "code": "MIN5000",
            "discount_type": "fixed",
            "discount_value": 100,
            "usage_type": "unlimited",
            "min_cart_value": 5000,
            "status": "active",
        },
        headers=auth_headers(admin_token),
    ).status_code == 200

    signup(client, username="minimumcartbuyer")
    buyer_token = login(client, username="minimumcartbuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(buyer_token)).json()[0]
    first_option = first_book["options"][0]
    assert client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    ).status_code == 200
    response = client.post(
        "/cart/coupon/apply",
        json={"code": "MIN5000"},
        headers=auth_headers(buyer_token),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Minimum cart value of ₹5,000 is required to use this coupon."


def test_admin_payment_settings_control_customer_upi(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    public_settings = client.get("/payment-settings")
    assert public_settings.status_code == 200
    assert public_settings.json()["upi_id"] == "testmerchant@ybl"

    admin_settings = client.get("/admin/settings/payment", headers=auth_headers(admin_token))
    assert admin_settings.status_code == 200
    assert admin_settings.json()["upi_id"] == "testmerchant@ybl"
    assert client.get("/contact-settings").json()["phone_number"] == "9966030017"

    update_response = client.put(
        "/admin/settings/payment",
        json={"upi_id": "newaccount@ybl", "footer_contact_number": "9123456789"},
        headers=auth_headers(admin_token),
    )
    assert update_response.status_code == 200
    assert update_response.json() == {
        "upi_id": "newaccount@ybl",
        "footer_contact_number": "9123456789",
        "message": "Settings updated successfully.",
    }
    assert client.get("/payment-settings").json()["upi_id"] == "newaccount@ybl"
    assert client.get("/contact-settings").json()["phone_number"] == "9123456789"

    contact_only_response = client.put(
        "/admin/settings/payment",
        json={"footer_contact_number": "9012345678"},
        headers=auth_headers(admin_token),
    )
    assert contact_only_response.status_code == 200
    assert contact_only_response.json()["upi_id"] == "newaccount@ybl"
    assert client.get("/contact-settings").json()["phone_number"] == "9012345678"

    signup(client, username="paymentbuyer")
    buyer_token = login(client, username="paymentbuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(buyer_token)).json()[0]
    first_option = first_book["options"][0]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    assert order_response.json()["upi_id"] == "newaccount@ybl"


def test_payment_settings_reject_invalid_upi_and_non_admin(client, app_module):
    signup(client, username="normalpaymentuser")
    user_token = login(client, username="normalpaymentuser").json()["access_token"]
    forbidden_response = client.put(
        "/admin/settings/payment",
        json={"upi_id": "userupdate@ybl"},
        headers=auth_headers(user_token),
    )
    assert forbidden_response.status_code == 403

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    invalid_response = client.put(
        "/admin/settings/payment",
        json={"upi_id": "not valid"},
        headers=auth_headers(admin_token),
    )
    assert invalid_response.status_code == 422
    assert invalid_response.json()["detail"] == "Please enter a valid UPI ID."

    empty_response = client.put(
        "/admin/settings/payment",
        json={"upi_id": ""},
        headers=auth_headers(admin_token),
    )
    assert empty_response.status_code == 422
    assert empty_response.json()["detail"] == "Please enter a valid UPI ID."

    invalid_contact_response = client.put(
        "/admin/settings/payment",
        json={"upi_id": "admin@ybl", "footer_contact_number": "123"},
        headers=auth_headers(admin_token),
    )
    assert invalid_contact_response.status_code == 422
    assert invalid_contact_response.json()["detail"] == "Enter a valid 10-digit footer contact number."


def test_book_vendor_cost_profit_coupon_and_history_snapshots(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/demo/raw/upload/book_pdfs/{book_id}/profit.pdf",
            "pdf_public_id": f"book_pdfs/{book_id}/profit",
        },
    )
    settings_response = client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 50,
            "customer_double_rate": 40,
            "customer_additional_charge": 0,
            "vendor_single_rate": 30,
            "vendor_double_rate": 20,
            "vendor_additional_charge": 0,
        },
        headers=auth_headers(admin_token),
    )
    assert settings_response.status_code == 200
    book_response = client.post(
        "/admin/books",
        json={"name": "Profit Book", "year": "Y30"},
        headers=auth_headers(admin_token),
    )
    assert book_response.status_code == 200
    book_id = book_response.json()["id"]
    upload_response = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("profit-book.pdf", build_pdf_bytes(page_count=1), "application/pdf")},
        headers=auth_headers(admin_token),
    )
    assert upload_response.status_code == 200
    options = upload_response.json()["options"]
    assert {option["print_type"]: option["price"] for option in options} == {"single": 50, "double": 20}
    assert {option["print_type"]: option["mode"] for option in options} == {"single": "", "double": ""}

    coupon_response = client.post(
        "/admin/coupons",
        json={
            "code": "PROFIT50",
            "discount_type": "fixed",
            "discount_value": 50,
            "usage_type": "unlimited",
            "min_cart_value": 1,
            "status": "active",
        },
        headers=auth_headers(admin_token),
    )
    assert coupon_response.status_code == 200

    signup(client, username="profitbuyer")
    buyer_token = login(client, username="profitbuyer").json()["access_token"]
    cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": book_id,
            "mode": "",
            "print_type": "single",
            "quantity": 3,
        },
        headers=auth_headers(buyer_token),
    )
    assert cart_response.status_code == 200
    assert cart_response.json()["total_price"] == 150

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
            "coupon_code": "PROFIT50",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    admin_order = next(
        order for order in client.get("/admin/orders", headers=auth_headers(admin_token)).json()
        if order["id"] == order_id
    )
    assert admin_order["total_amount"] == 100
    assert admin_order["vendor_total_cost"] == 90
    assert admin_order["profit"] == 10
    assert admin_order["items"][0]["customer_total_price"] == 100
    assert admin_order["items"][0]["vendor_total_cost"] == 90
    assert admin_order["items"][0]["profit"] == 10

    assert client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 50,
            "customer_double_rate": 40,
            "customer_additional_charge": 0,
            "vendor_single_rate": 40,
            "vendor_double_rate": 20,
            "vendor_additional_charge": 0,
        },
        headers=auth_headers(admin_token),
    ).status_code == 200
    historical_order = next(
        order for order in client.get("/admin/orders", headers=auth_headers(admin_token)).json()
        if order["id"] == order_id
    )
    assert historical_order["vendor_total_cost"] == 90
    assert historical_order["profit"] == 10


def test_batch_financial_totals_use_order_snapshots(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/demo/raw/upload/book_pdfs/{book_id}/batch.pdf",
            "pdf_public_id": f"book_pdfs/{book_id}/batch",
        },
    )
    assert client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 60,
            "customer_double_rate": 45,
            "customer_additional_charge": 0,
            "vendor_single_rate": 35,
            "vendor_double_rate": 25,
            "vendor_additional_charge": 0,
        },
        headers=auth_headers(admin_token),
    ).status_code == 200
    book_id = client.post(
        "/admin/books",
        json={"name": "Batch Profit Book", "year": "Y30"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    assert client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("batch-profit-book.pdf", build_pdf_bytes(page_count=1), "application/pdf")},
        headers=auth_headers(admin_token),
    ).status_code == 200

    order_ids = []
    for username, quantity in [("batchprofit1", 1), ("batchprofit2", 2)]:
        signup(client, username=username)
        token = login(client, username=username).json()["access_token"]
        client.post(
            "/cart/items",
            json={
                "item_type": "book",
                "book_id": book_id,
                "mode": "",
                "print_type": "single",
                "quantity": quantity,
            },
            headers=auth_headers(token),
        )
        order_response = client.post(
            "/orders",
            json={
                "delivery_type": "hostel",
                "hostel_name": "Himalaya",
                "contact_number": "9876543210",
                "alternate_contact_number": "",
            },
            headers=auth_headers(token),
        )
        order_ids.append(order_response.json()["order_id"])
        assert client.put(
            f"/admin/orders/{order_response.json()['order_id']}/status?status=approved",
            headers=auth_headers(admin_token),
        ).status_code == 200

    batch_response = client.post(
        "/admin/batches",
        json={"order_ids": order_ids},
        headers=auth_headers(admin_token),
    )
    assert batch_response.status_code == 200
    batch = batch_response.json()
    assert batch["total_revenue"] == 180
    assert batch["total_vendor_cost"] == 105
    assert batch["total_profit"] == 75

    detail = client.get(f"/admin/batches/{batch['id']}", headers=auth_headers(admin_token)).json()
    assert detail["total_revenue"] == 180
    assert detail["total_vendor_cost"] == 105
    assert detail["total_profit"] == 75
    assert detail["consolidated"][0]["customer_revenue"] == 180
    assert detail["consolidated"][0]["vendor_cost"] == 105
    assert detail["consolidated"][0]["profit"] == 75


def test_updating_pdf_pricing_recalculates_existing_book_prices(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/demo/raw/upload/book_pdfs/{book_id}/pricing.pdf",
            "pdf_public_id": f"book_pdfs/{book_id}/pricing",
        },
    )
    assert client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 10,
            "customer_double_rate": 8,
            "customer_additional_charge": 50,
            "vendor_single_rate": 5,
            "vendor_double_rate": 4,
            "vendor_additional_charge": 20,
        },
        headers=auth_headers(admin_token),
    ).status_code == 200

    book_id = client.post(
        "/admin/books",
        json={"name": "Auto Price Book", "year": "Y31"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    upload_response = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("auto-price.pdf", build_pdf_bytes(page_count=10), "application/pdf")},
        headers=auth_headers(admin_token),
    )
    assert upload_response.status_code == 200
    assert {option["print_type"]: option["price"] for option in upload_response.json()["options"]} == {
        "single": 150,
        "double": 90,
    }

    update_response = client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 12,
            "customer_double_rate": 9,
            "customer_additional_charge": 60,
            "vendor_single_rate": 6,
            "vendor_double_rate": 5,
            "vendor_additional_charge": 25,
        },
        headers=auth_headers(admin_token),
    )
    assert update_response.status_code == 200
    assert update_response.json()["updated_books"] == 1
    assert update_response.json()["updated_options"] == 2

    refreshed_book = next(
        book for book in client.get("/admin/books", headers=auth_headers(admin_token)).json()
        if book["id"] == book_id
    )
    assert {option["print_type"]: option["price"] for option in refreshed_book["options"]} == {
        "single": 180,
        "double": 105,
    }


def test_admin_pdf_pricing_settings_drive_custom_pdf_profit(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    settings_response = client.put(
        "/admin/settings/pdf-pricing",
        json={
            "customer_single_rate": 5,
            "customer_double_rate": 8,
            "customer_additional_charge": 10,
            "vendor_single_rate": 3,
            "vendor_double_rate": 5,
            "vendor_additional_charge": 5,
        },
        headers=auth_headers(admin_token),
    )
    assert settings_response.status_code == 200

    single_quote = client.get("/pricing/pdf?total_pages=10&print_type=single")
    assert single_quote.status_code == 200
    assert single_quote.json()["total_price"] == 60

    double_quote = client.get("/pricing/pdf?total_pages=10&print_type=double")
    assert double_quote.status_code == 200
    assert double_quote.json()["total_price"] == 50

    signup(client, username="pdfprofitbuyer")
    buyer_token = login(client, username="pdfprofitbuyer").json()["access_token"]
    upload_response = client.post(
        "/api/uploads/pdf",
        data={"total_pages": "10", "print_type": "double", "quantity": "1"},
        files={"file": ("profit-custom.pdf", build_pdf_bytes(page_count=10), "application/pdf")},
        headers=auth_headers(buyer_token),
    )
    assert upload_response.status_code == 200
    upload_payload = upload_response.json()
    assert upload_payload["calculated_price"] == 50
    assert "vendor_total_cost" not in upload_payload
    assert "profit" not in upload_payload

    assert client.post(
        "/cart/items",
        json={
            "item_type": "pdf",
            "upload_id": upload_payload["id"],
            "stored_filename": upload_payload["stored_filename"],
            "total_pages": 10,
            "print_type": "double",
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    ).status_code == 200

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    admin_order = next(
        order for order in client.get("/admin/orders", headers=auth_headers(admin_token)).json()
        if order["id"] == order_id
    )
    assert admin_order["total_amount"] == 50
    assert admin_order["vendor_total_cost"] == 30
    assert admin_order["profit"] == 20
    assert admin_order["items"][0]["vendor_total_cost"] == 30
    assert admin_order["items"][0]["profit"] == 20


def test_payment_verification_is_idempotent_without_header(client):
    signup(client, username="verifybuyer")
    token = login(client, username="verifybuyer").json()["access_token"]

    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    first_option = first_book["options"][0]
    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(token),
    )
    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(token),
    )
    order_id = order_response.json()["order_id"]
    payload = {"order_id": order_id, "utr_number": "UTR123456", "transaction_id": "TXN123456"}

    first = client.post("/payment/submit-verification", json=payload, headers=auth_headers(token))
    second = client.post("/payment/submit-verification", json=payload, headers=auth_headers(token))

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["order_id"] == order_id
    assert second.json()["order"]["id"] == order_id
    assert second.json()["order"]["payment_status"] == "pending_verification"
    assert second.json()["order"]["utr_number"] == "UTR123456"
    assert second.json()["order"]["transaction_id"] == "TXN123456"
    assert len(second.json()["order"]["items"]) == 1


def test_payment_verification_allows_missing_transaction_id_and_returns_receipt_order(client):
    signup(client, username="receiptbuyer")
    token = login(client, username="receiptbuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    first_option = first_book["options"][0]
    assert client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(token),
    ).status_code == 200
    order_id = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(token),
    ).json()["order_id"]
    response = client.post(
        "/payment/submit-verification",
        json={"order_id": order_id, "utr_number": "UTR654321"},
        headers=auth_headers(token),
    )
    assert response.status_code == 200
    assert response.json()["order"]["transaction_id"] in (None, "")


def test_login_rejects_invalid_credentials(client):
    signup(client)
    response = login(client, password="Wrongpass123!")

    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect password."


def test_invalid_token_returns_401(client):
    response = client.get("/cart", headers=auth_headers("not-a-real-token"))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication"


def test_login_returns_user_not_found_for_missing_user(client):
    response = login(client, username="missing-user")

    assert response.status_code == 404
    assert response.json()["detail"] == "No user found. Please sign up."


def test_login_is_case_insensitive(client):
    signup(client, username="AbHiNaV", password="Strongpass123!")
    response = login(client, username="ABHINAV", password="Strongpass123!")

    assert response.status_code == 200
    assert response.json()["access_token"]


def test_signup_rejects_weak_password(client):
    response = signup(client, username="secureuser", password="123")

    assert response.status_code == 422
    assert response.json()["detail"] == "Password must be at least 4 characters"


def test_non_admin_cannot_access_dashboard(client):
    signup(client)
    token = login(client).json()["access_token"]

    response = client.get("/admin/dashboard", headers=auth_headers(token))

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"


def test_delivery_role_can_view_and_complete_delivery_orders(client, app_module):
    signup(client, username="buyer")
    buyer_token = login(client, username="buyer").json()["access_token"]

    books_response = client.get("/books", headers=auth_headers(buyer_token))
    first_book = books_response.json()[0]
    first_option = first_book["options"][0]

    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    ready_response = client.put(
        f"/admin/orders/{order_id}/status?status=ready_for_delivery",
        headers=auth_headers(admin_token),
    )
    assert ready_response.status_code == 200

    create_delivery_user(app_module)
    delivery_token = login(client, username="deliveryuser").json()["access_token"]

    operational_response = client.get("/manager/orders", headers=auth_headers(delivery_token))
    assert operational_response.status_code == 200
    operational_order = next(item for item in operational_response.json() if item["id"] == order_id)
    assert operational_order["user_name"] == "buyer"
    assert not {"amount", "total_amount", "payment_method", "utr", "transaction_id", "profit"} & set(operational_order)
    assert client.get("/accountant/payments", headers=auth_headers(delivery_token)).status_code == 403

    delivery_orders_response = client.get("/delivery/orders", headers=auth_headers(delivery_token))
    assert delivery_orders_response.status_code == 200
    delivery_orders = delivery_orders_response.json()
    assert len(delivery_orders) == 1
    assert delivery_orders[0]["status"] == "ready_for_delivery"
    assert delivery_orders[0]["user_name"] == "buyer"
    assert delivery_orders[0]["contact_number"] == "9876543210"
    assert delivery_orders[0]["hostel_name"] == "Himalaya"
    assert len(delivery_orders[0]["items"]) == 1

    delivered_response = client.put(
        f"/delivery/orders/{order_id}/delivered",
        headers=auth_headers(delivery_token),
    )
    assert delivered_response.status_code == 200
    assert delivered_response.json()["message"] == "Order marked delivered"

    empty_response = client.get("/delivery/orders", headers=auth_headers(delivery_token))
    assert empty_response.status_code == 200
    assert empty_response.json() == []

    # Managers must lose access to delivered customer records, including direct calls.
    manager_orders = client.get("/manager/orders", headers=auth_headers(delivery_token))
    assert manager_orders.status_code == 200
    assert all(item["id"] != order_id for item in manager_orders.json())
    assert client.put(
        f"/manager/orders/{order_id}/status",
        json={"status": "out_for_delivery"},
        headers=auth_headers(delivery_token),
    ).status_code == 404

    # Admin history remains intact, including the independently paid payment status.
    admin_order = next(item for item in client.get("/admin/orders", headers=auth_headers(admin_token)).json() if item["id"] == order_id)
    assert admin_order["status"] == "delivered"
    assert admin_order["payment_status"] == "paid"


def test_manager_can_create_non_financial_batch_without_duplicate_assignment(client, app_module):
    signup(client, username="batchbuyer")
    buyer_token = login(client, username="batchbuyer").json()["access_token"]
    add_first_book_to_cart(client, buyer_token)
    created = create_order_for(client, buyer_token, contact="9123456789")
    assert created.status_code == 200
    order_id = created.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    assert client.put(f"/admin/orders/{order_id}/status?status=approved", headers=auth_headers(admin_token)).status_code == 200

    create_delivery_user(app_module, username="managerbatch")
    manager_token = login(client, username="managerbatch").json()["access_token"]
    manager_headers = auth_headers(manager_token)

    batch_response = client.post("/manager/batches", json={"order_ids": [order_id]}, headers=manager_headers)
    assert batch_response.status_code == 200, batch_response.text
    batch = batch_response.json()
    assert batch["total_orders"] == 1
    assert not {"total_revenue", "total_vendor_cost", "total_profit"} & set(batch)

    detail = client.get(f"/manager/batches/{batch['id']}", headers=manager_headers)
    assert detail.status_code == 200
    assert detail.json()["orders"][0]["id"] == order_id
    assert not {"amount", "total_amount", "payment_method", "profit"} & set(detail.json()["orders"][0])

    # An already-batched order cannot be included in another batch.
    duplicate = client.post("/manager/batches", json={"order_ids": [order_id]}, headers=manager_headers)
    assert duplicate.status_code == 409

    printing_export = client.get(f"/manager/batches/{batch['id']}/printing-excel", headers=manager_headers)
    assert printing_export.status_code == 200
    rows = read_xlsx_rows(printing_export.content)
    assert "Customer revenue" not in rows[0]
    assert "Profit" not in rows[0]


def test_cashfree_payment_attempt_only_creates_order_after_server_verification(client, app_module, monkeypatch):
    signup(client, username="cashfreebuyer")
    token = login(client, username="cashfreebuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    option = first_book["options"][0]
    assert client.post("/cart/items", json={"item_type": "book", "book_id": first_book["id"], "mode": option["mode"], "print_type": option["print_type"], "quantity": 1}, headers=auth_headers(token)).status_code == 200

    def fake_cashfree(method, path, **kwargs):
        if method == "POST":
            return {"payment_session_id": "session_test"}
        return {"order_status": "PAID", "order_currency": "INR", "order_amount": kwargs.get("amount", 0) or attempt_amount[0]}

    attempt_amount = [0]
    monkeypatch.setattr(app_module, "cashfree_request", fake_cashfree)
    payload = {"user_name": "Cashfree Buyer", "college_id": "24CS1001", "delivery_type": "hostel", "hostel_name": "Himalaya", "block": "A", "room_number": "101", "delivery_address": "Himalaya A 101", "contact_number": "9876543210"}
    created = client.post("/payment/cashfree/session", json=payload, headers={**auth_headers(token), "Idempotency-Key": "cashfree-test-attempt"})
    assert created.status_code == 200, created.text
    attempt_amount[0] = created.json()["amount"]
    assert client.get("/my-orders", headers=auth_headers(token)).json() == []
    verified = client.post(f"/payment/cashfree/verify/{created.json()['order_id']}", headers=auth_headers(token))
    assert verified.status_code == 200 and verified.json()["status"] == "PAID"
    orders = client.get("/my-orders", headers=auth_headers(token)).json()
    assert len(orders) == 1 and orders[0]["college_id"] == "24CS1001"


def test_cashfree_failed_payment_does_not_create_an_order(client, app_module, monkeypatch):
    signup(client, username="cashfreefailed")
    token = login(client, username="cashfreefailed").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(token)).json()[0]
    option = first_book["options"][0]
    assert client.post("/cart/items", json={"item_type": "book", "book_id": first_book["id"], "mode": option["mode"], "print_type": option["print_type"], "quantity": 1}, headers=auth_headers(token)).status_code == 200

    def fake_cashfree(method, _path, **_kwargs):
        return {"payment_session_id": "session_failed"} if method == "POST" else {"order_status": "TERMINATED", "order_currency": "INR", "order_amount": 0}

    monkeypatch.setattr(app_module, "cashfree_request", fake_cashfree)
    payload = {"user_name": "Cashfree Failed", "college_id": "24CS1002", "delivery_type": "dayscholar", "hostel_name": "", "contact_number": "9876543210"}
    created = client.post("/payment/cashfree/session", json=payload, headers={**auth_headers(token), "Idempotency-Key": "cashfree-failed-attempt"})
    assert created.status_code == 200, created.text

    verified = client.post(f"/payment/cashfree/verify/{created.json()['order_id']}", headers=auth_headers(token))
    assert verified.status_code == 200
    assert verified.json()["status"] == "FAILED"
    assert client.get("/my-orders", headers=auth_headers(token)).json() == []


def test_delivered_order_feedback_is_persisted_and_visible_to_admin(client, app_module):
    signup(client, username="feedbackbuyer")
    buyer_token = login(client, username="feedbackbuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(buyer_token)).json()[0]
    first_option = first_book["options"][0]
    assert client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    ).status_code == 200
    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    assert client.put(
        f"/admin/orders/{order_id}/status?status=ready_for_delivery",
        headers=auth_headers(admin_token),
    ).status_code == 200
    create_delivery_user(app_module)
    delivery_token = login(client, username="deliveryuser").json()["access_token"]
    assert client.put(
        f"/delivery/orders/{order_id}/delivered",
        headers=auth_headers(delivery_token),
    ).status_code == 200

    submission = client.post(
        f"/orders/{order_id}/feedback",
        json={"rating": 5, "category": "Delivery", "comment": "Fast and careful delivery."},
        headers=auth_headers(buyer_token),
    )
    assert submission.status_code == 200
    saved = submission.json()
    assert saved["rating"] == 5
    assert saved["category"] == "Delivery"
    assert saved["status"] == "new"
    assert client.get(f"/orders/{order_id}/feedback", headers=auth_headers(buyer_token)).json()["id"] == saved["id"]

    duplicate = client.post(
        f"/orders/{order_id}/feedback",
        json={"rating": 5},
        headers=auth_headers(buyer_token),
    )
    assert duplicate.status_code == 409
    assert client.post(
        f"/orders/{order_id}/feedback",
        json={"rating": 0},
        headers=auth_headers(buyer_token),
    ).status_code == 422
    assert client.get("/admin/feedback", headers=auth_headers(buyer_token)).status_code == 403

    admin_feedback = client.get("/admin/feedback", headers=auth_headers(admin_token))
    assert admin_feedback.status_code == 200
    assert admin_feedback.json()["summary"]["total"] == 1
    assert admin_feedback.json()["items"] == [{
        **saved,
        "username": "feedbackbuyer",
        "order_ref": f"BP{order_id}",
        "source": "order",
    }]


def test_profile_feedback_is_persisted_without_an_order(client, app_module):
    signup(client, username="profilefeedback")
    user_token = login(client, username="profilefeedback").json()["access_token"]
    submission = client.post(
        "/feedback",
        json={"rating": 4, "category": "Website Experience", "comment": "The ordering flow is easy to use."},
        headers=auth_headers(user_token),
    )
    assert submission.status_code == 200
    saved = submission.json()
    assert saved["order_id"] is None
    assert saved["source"] == "general"

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    dashboard = client.get("/admin/feedback", headers=auth_headers(admin_token))
    assert dashboard.status_code == 200
    assert dashboard.json()["summary"]["total"] == 1
    assert dashboard.json()["items"] == [{
        **saved,
        "username": "profilefeedback",
        "order_ref": "General",
    }]


def test_order_feedback_is_available_after_order_submission(client):
    signup(client, username="receiptfeedback")
    user_token = login(client, username="receiptfeedback").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(user_token)).json()[0]
    first_option = first_book["options"][0]
    assert client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(user_token),
    ).status_code == 200
    order = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(user_token),
    )
    assert order.status_code == 200
    feedback = client.post(
        f"/orders/{order.json()['order_id']}/feedback",
        json={"rating": 4, "category": "Payment", "comment": "The payment instructions were clear."},
        headers=auth_headers(user_token),
    )
    assert feedback.status_code == 200
    assert feedback.json()["rating"] == 4


def test_faster_delivery_is_priced_per_cart_item_and_visible_after_payment(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    settings = client.put(
        "/admin/faster-delivery/settings",
        json={
            "standard_estimated": "Regular", "faster_price": 15, "faster_estimated": "2 days", "faster_enabled": True,
            "fastest_price": 30, "fastest_estimated": "24 hours", "fastest_enabled": True,
        },
        headers=auth_headers(admin_token),
    )
    assert settings.status_code == 200

    signup(client, username="prioritybuyer")
    buyer_token = login(client, username="prioritybuyer").json()["access_token"]
    first_book = client.get("/books", headers=auth_headers(buyer_token)).json()[0]
    first_option = first_book["options"][0]
    added = client.post(
        "/cart/items",
        json={"item_type": "book", "book_id": first_book["id"], "mode": first_option["mode"], "print_type": first_option["print_type"], "quantity": 2},
        headers=auth_headers(buyer_token),
    )
    assert added.status_code == 200
    selected = client.patch(f"/cart/items/{added.json()['id']}", json={"delivery_speed": "fastest"}, headers=auth_headers(buyer_token))
    assert selected.status_code == 200
    assert selected.json()["delivery_total_charge"] == 60

    created = client.post(
        "/orders",
        json={"delivery_type": "hostel", "hostel_name": "Himalaya", "contact_number": "9876543210", "alternate_contact_number": ""},
        headers=auth_headers(buyer_token),
    )
    assert created.status_code == 200
    order_id = created.json()["order_id"]
    assert created.json()["total_amount"] == first_option["price"] * 2 + 60
    assert client.get("/admin/faster-delivery/orders", headers=auth_headers(admin_token)).json() == []

    assert client.put(f"/admin/orders/{order_id}/status?status=approved", headers=auth_headers(admin_token)).status_code == 200
    priority = client.get("/admin/faster-delivery/orders", headers=auth_headers(admin_token)).json()
    assert len(priority) == 1
    assert priority[0]["delivery_upgrade_total"] == 60
    assert priority[0]["items"][0]["delivery_speed"] == "fastest"
    assert client.patch(
        f"/admin/faster-delivery/orders/{order_id}", json={"status": "processing"}, headers=auth_headers(buyer_token)
    ).status_code == 403
    updated = client.patch(
        f"/admin/faster-delivery/orders/{order_id}", json={"status": "processing"}, headers=auth_headers(admin_token)
    )
    assert updated.status_code == 200 and updated.json()["status"] == "processing"
    assert client.get("/admin/faster-delivery/orders", headers=auth_headers(admin_token)).json()[0]["priority_fulfilment_status"] == "processing"
    assert client.put(
        "/admin/faster-delivery/settings",
        json={
            "standard_estimated": "Regular", "faster_price": 99, "faster_estimated": "3 days", "faster_enabled": True,
            "fastest_price": 99, "fastest_estimated": "Tomorrow", "fastest_enabled": True,
        },
        headers=auth_headers(admin_token),
    ).status_code == 200
    assert client.get("/admin/faster-delivery/orders", headers=auth_headers(admin_token)).json()[0]["items"][0]["delivery_total_charge"] == 60


def test_admin_can_reset_revenue(client, app_module):
    signup(client, username="buyer")
    buyer_token = login(client, username="buyer").json()["access_token"]

    books_response = client.get("/books", headers=auth_headers(buyer_token))
    first_book = books_response.json()[0]
    first_option = first_book["options"][0]

    client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    client.put(
        f"/admin/orders/{order_id}/status?status=paid",
        headers=auth_headers(admin_token),
    )

    dashboard_response = client.get("/admin/dashboard", headers=auth_headers(admin_token))
    assert dashboard_response.status_code == 200
    assert dashboard_response.json()["total_revenue"] > 0

    reset_response = client.post("/admin/dashboard/reset-revenue", headers=auth_headers(admin_token))
    assert reset_response.status_code == 200
    assert reset_response.json()["total_revenue"] == 0.0

    refreshed_dashboard = client.get("/admin/dashboard", headers=auth_headers(admin_token))
    assert refreshed_dashboard.status_code == 200
    assert refreshed_dashboard.json()["total_revenue"] == 0.0


def test_book_can_have_simple_price_without_mode_or_side(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    create_book_response = client.post(
        "/admin/books",
        json={"name": "Simple Book", "year": "Y26"},
        headers=auth_headers(admin_token),
    )
    assert create_book_response.status_code == 200
    book_id = create_book_response.json()["id"]

    option_response = client.post(
        "/admin/book-options",
        json={
            "book_id": book_id,
            "mode": "",
            "print_type": "",
            "price": 99,
        },
        headers=auth_headers(admin_token),
    )
    assert option_response.status_code == 200
    assert option_response.json()["print_type"] == ""

    signup(client, username="simplebuyer")
    buyer_token = login(client, username="simplebuyer").json()["access_token"]

    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": book_id,
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200
    assert add_cart_response.json()["print_type"] == ""
    assert add_cart_response.json()["mode"] == ""


def test_special_request_book_carries_leave_date_and_reason(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    create_book_response = client.post(
        "/admin/books",
        json={"name": "Leave Card", "year": "Y26", "requires_details": True},
        headers=auth_headers(admin_token),
    )
    assert create_book_response.status_code == 200
    book_id = create_book_response.json()["id"]
    assert create_book_response.json()["requires_details"] is True

    option_response = client.post(
        "/admin/book-options",
        json={"book_id": book_id, "mode": "", "print_type": "", "price": 150},
        headers=auth_headers(admin_token),
    )
    assert option_response.status_code == 200

    signup(client, username="leavebuyer")
    buyer_token = login(client, username="leavebuyer").json()["access_token"]

    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": book_id,
            "quantity": 1,
            "leave_date": "2026-03-20",
            "leave_to_date": "2026-03-25",
            "request_reason": "Need approval for leave",
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200
    assert add_cart_response.json()["leave_date"] == "2026-03-20"
    assert add_cart_response.json()["leave_to_date"] == "2026-03-25"
    assert add_cart_response.json()["request_reason"] == "Need approval for leave"

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200

    admin_orders_response = client.get("/admin/orders", headers=auth_headers(admin_token))
    assert admin_orders_response.status_code == 200
    admin_order_items = admin_orders_response.json()[0]["items"]
    assert admin_order_items[0]["leave_date"] == "2026-03-20"
    assert admin_order_items[0]["leave_to_date"] == "2026-03-25"
    assert admin_order_items[0]["request_reason"] == "Need approval for leave"


def test_pinned_books_are_shown_first(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    pinned_response = client.post(
        "/admin/books",
        json={"name": "Pinned Book", "year": "Y26", "is_pinned": True},
        headers=auth_headers(admin_token),
    )
    assert pinned_response.status_code == 200

    normal_response = client.post(
        "/admin/books",
        json={"name": "Normal Book", "year": "Y26", "is_pinned": False},
        headers=auth_headers(admin_token),
    )
    assert normal_response.status_code == 200

    books_response = client.get("/books")
    assert books_response.status_code == 200
    books = books_response.json()
    pinned_index = next(i for i, book in enumerate(books) if book["name"] == "Pinned Book")
    normal_index = next(i for i, book in enumerate(books) if book["name"] == "Normal Book")
    assert pinned_index < normal_index


def test_order_and_print_queue_flow(client, app_module):
    signup(client, username="buyer")
    buyer_token = login(client, username="buyer").json()["access_token"]

    books_response = client.get("/books", headers=auth_headers(buyer_token))
    assert books_response.status_code == 200
    first_book = books_response.json()[0]
    first_option = first_book["options"][0]
 
    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 2,
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "A Block",
            "contact_number": "9876543210",
            "alternate_contact_number": "9876543211",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    dashboard_response = client.get("/admin/dashboard", headers=auth_headers(admin_token))
    assert dashboard_response.status_code == 200
    assert dashboard_response.json()["total_orders"] == 1
    assert dashboard_response.json()["pending_orders"] == 1

    set_paid_response = client.put(
        f"/admin/orders/{order_id}/status?status=paid",
        headers=auth_headers(admin_token),
    )
    assert set_paid_response.status_code == 200

    queue_response = client.get("/admin/print-queue", headers=auth_headers(admin_token))
    assert queue_response.status_code == 200
    queue_items = queue_response.json()
    assert len(queue_items) == 1
    assert queue_items[0]["quantity"] == 2
    assert queue_items[0]["group_id"]

    start_response = client.post(
        f"/admin/start-print/{queue_items[0]['group_id']}",
        headers=auth_headers(admin_token),
    )
    assert start_response.status_code == 200
    assert start_response.json()["message"] == "Printing started"

    complete_response = client.post(
        f"/admin/mark-printed/{queue_items[0]['group_id']}",
        headers=auth_headers(admin_token),
    )
    assert complete_response.status_code == 200
    assert complete_response.json()["message"] == "Queue item marked printed"

    empty_queue_response = client.get("/admin/print-queue", headers=auth_headers(admin_token))
    assert empty_queue_response.status_code == 200
    assert empty_queue_response.json() == []


def test_admin_can_create_print_batch_and_export_excel(client, app_module):
    signup(client, username="batchbuyer")
    buyer_token = login(client, username="batchbuyer").json()["access_token"]

    books_response = client.get("/books", headers=auth_headers(buyer_token))
    first_book = books_response.json()[0]
    first_option = first_book["options"][0]

    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": first_book["id"],
            "mode": first_option["mode"],
            "print_type": first_option["print_type"],
            "quantity": 2,
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    approve_response = client.put(
        f"/admin/orders/{order_id}/status?status=approved",
        headers=auth_headers(admin_token),
    )
    assert approve_response.status_code == 200

    batch_response = client.post(
        "/admin/batches",
        json={"order_ids": [order_id]},
        headers=auth_headers(admin_token),
    )
    assert batch_response.status_code == 200
    batch_payload = batch_response.json()
    assert batch_payload["id"]
    assert batch_payload["status"] == "created"
    assert batch_payload["total_orders"] == 1

    batches_response = client.get("/admin/batches", headers=auth_headers(admin_token))
    assert batches_response.status_code == 200
    assert len(batches_response.json()) == 1

    excel_response = client.get(
        f"/admin/batches/{batch_payload['id']}/printing-excel",
        headers=auth_headers(admin_token),
    )
    assert excel_response.status_code == 200
    assert excel_response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert excel_response.content.startswith(b"PK")

    start_response = client.post(
        f"/admin/batches/{batch_payload['id']}/start-printing",
        headers=auth_headers(admin_token),
    )
    assert start_response.status_code == 200

    refreshed_orders = client.get("/admin/orders", headers=auth_headers(admin_token)).json()
    refreshed_order = next(order for order in refreshed_orders if order["id"] == order_id)
    assert refreshed_order["status"] == "printing"
    assert refreshed_order["batch_ref_id"] == batch_payload["id"]


def test_pdf_upload_cart_and_admin_download_flow(client, app_module):
    signup(client, username="pdfbuyer")
    buyer_token = login(client, username="pdfbuyer").json()["access_token"]

    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF"
    )

    upload_response = client.post(
        "/api/uploads/pdf",
        data={"total_pages": "60", "quantity": "1"},
        files={"file": ("notes.pdf", pdf_bytes, "application/pdf")},
        headers=auth_headers(buyer_token),
    )
    assert upload_response.status_code == 200
    upload_payload = upload_response.json()
    assert upload_payload["total_pages"] == 60
    assert upload_payload["stored_filename"]
    assert upload_payload["calculated_price"] == 120.0

    add_cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "pdf",
            "upload_id": upload_payload["id"],
            "stored_filename": upload_payload["stored_filename"],
            "total_pages": upload_payload["total_pages"],
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    assert add_cart_response.status_code == 200
    cart_payload = add_cart_response.json()
    assert cart_payload["item_type"] == "pdf"
    assert cart_payload["upload_id"] == upload_payload["id"]
    assert cart_payload["item_name"] == "notes.pdf"
    assert cart_payload["total_price"] == 120.0

    cart_response = client.get("/cart", headers=auth_headers(buyer_token))
    assert cart_response.status_code == 200
    cart_items = cart_response.json()["items"]
    assert len(cart_items) == 1
    assert cart_items[0]["upload"]["stored_filename"] == upload_payload["stored_filename"]

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    admin_orders_response = client.get("/admin/orders", headers=auth_headers(admin_token))
    assert admin_orders_response.status_code == 200
    admin_orders = admin_orders_response.json()
    assert len(admin_orders) == 1
    assert len(admin_orders[0]["items"]) == 1
    assert admin_orders[0]["items"][0]["stored_filename"] == upload_payload["stored_filename"]
    assert admin_orders[0]["items"][0]["original_filename"] == "notes.pdf"


def test_admin_book_crud_includes_pricing_options(client, app_module):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    created_response = client.post(
        "/admin/books",
        json={"name": "Catalogue Test", "year": "Y27", "is_pinned": True},
        headers=auth_headers(admin_token),
    )
    assert created_response.status_code == 200
    book_id = created_response.json()["id"]

    option_response = client.post(
        "/admin/book-options",
        json={
            "book_id": book_id,
            "mode": "a",
            "print_type": "double",
            "price": 72.5,
            "max_copies": 8,
        },
        headers=auth_headers(admin_token),
    )
    assert option_response.status_code == 200
    option_id = option_response.json()["id"]
    assert option_response.json()["mode"] == "a"
    assert option_response.json()["max_copies"] == 8

    catalogue_response = client.get("/admin/books", headers=auth_headers(admin_token))
    assert catalogue_response.status_code == 200
    catalogue_book = next(book for book in catalogue_response.json() if book["id"] == book_id)
    assert catalogue_book["is_pinned"] is True
    assert catalogue_book["options"][0]["mode"] == "a"
    assert catalogue_book["options"][0]["max_copies"] == 8

    update_response = client.put(
        f"/admin/books/{book_id}",
        json={"name": "Catalogue Test Updated", "year": "Y28", "is_active": False},
        headers=auth_headers(admin_token),
    )
    assert update_response.status_code == 200
    assert update_response.json()["name"] == "Catalogue Test Updated"
    assert update_response.json()["is_active"] is False

    option_update_response = client.put(
        f"/admin/book-options/{option_id}",
        json={"price": 80, "max_copies": 10},
        headers=auth_headers(admin_token),
    )
    assert option_update_response.status_code == 200
    assert option_update_response.json()["price"] == 80
    assert option_update_response.json()["max_copies"] == 10

    delete_response = client.delete(f"/admin/books/{book_id}", headers=auth_headers(admin_token))
    assert delete_response.status_code == 200
    assert delete_response.json()["archived"] is False
    remaining_books = client.get("/admin/books", headers=auth_headers(admin_token)).json()
    assert all(book["id"] != book_id for book in remaining_books)


def test_admin_can_upload_book_pdf_and_public_book_gets_preview_url(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/pvf1zpjs/raw/upload/batprint/books/book-{book_id}.pdf",
            "pdf_public_id": f"batprint/books/book-{book_id}",
        },
    )

    create_book_response = client.post(
        "/admin/books",
        json={"name": "PDF Preview Book", "year": "Y29"},
        headers=auth_headers(admin_token),
    )
    assert create_book_response.status_code == 200
    book_id = create_book_response.json()["id"]

    upload_response = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("preview.pdf", build_pdf_bytes(page_count=3), "application/pdf")},
        headers=auth_headers(admin_token),
    )
    assert upload_response.status_code == 200
    upload_payload = upload_response.json()
    assert upload_payload["page_count"] == 3
    assert upload_payload["has_pdf_preview"] is True
    assert "pdf_url" not in upload_payload
    assert "pdf_public_id" not in upload_payload

    public_books = client.get("/books").json()
    public_book = next(book for book in public_books if book["id"] == book_id)
    assert public_book["has_pdf_preview"] is True
    assert "pdf_url" not in public_book
    assert "pdf_preview_url" not in public_book
    assert "page_count" not in public_book
    assert "pdf_public_id" not in public_book


def test_book_pdf_upload_reports_storage_configuration_error(client, app_module, monkeypatch):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    book_id = client.post(
        "/admin/books",
        json={"name": "Storage Configuration Test", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)

    response = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("preview.pdf", build_pdf_bytes(), "application/pdf")},
        headers=auth_headers(admin_token),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "PDF upload service is not configured. Please contact support."


def test_book_preview_page_returns_persistent_webp_url_without_source_pdf_download(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/pvf1zpjs/raw/upload/v1786966177/batprint/books/book-{book_id}.pdf",
            "pdf_public_id": f"batprint/books/book-{book_id}.pdf",
        },
    )
    book_id = client.post(
        "/admin/books",
        json={"name": "Signed PDF Preview", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    assert client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("preview.pdf", build_pdf_bytes(page_count=1), "application/pdf")},
        headers=auth_headers(admin_token),
    ).status_code == 200

    monkeypatch.setattr(
        app_module,
        "get_cached_book_pdf_bytes",
        lambda _public_id: pytest.fail("customer preview must not download the source PDF"),
    )
    preview_response = client.get(f"/books/{book_id}/preview-page?page=1", follow_redirects=False)
    assert preview_response.status_code == 200
    assert "location" not in preview_response.headers
    assert preview_response.json()["preview_url"].endswith(f"book-{book_id}-page-1.webp")
    assert preview_response.json()["is_last_preview_page"] is True
    assert preview_response.json()["has_more_book_pages"] is False

    # The stored preview record remains usable without the source PDF download path.
    restarted_response = client.get(f"/books/{book_id}/pdf-preview?page=1", follow_redirects=False)
    assert restarted_response.status_code == 200
    assert restarted_response.json()["preview_url"] == preview_response.json()["preview_url"]


def test_admin_backfill_generates_persistent_previews_for_existing_books(client, app_module, monkeypatch):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/pvf1zpjs/raw/upload/batprint/books/book-{book_id}.pdf",
            "pdf_public_id": f"batprint/books/book-{book_id}.pdf",
        },
    )
    book_id = client.post(
        "/admin/books",
        json={"name": "Legacy Preview Content", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    db = app_module.SessionLocal()
    try:
        book = db.query(app_module.models.Book).filter(app_module.models.Book.id == book_id).first()
        book.pdf_url = "https://res.cloudinary.com/test/raw/upload/legacy.pdf"
        book.pdf_public_id = "legacy.pdf"
        book.page_count = 3
        db.commit()
    finally:
        db.close()

    generated = []
    monkeypatch.setattr(app_module, "get_cached_book_pdf_bytes", lambda _public_id: b"legacy-pdf")
    monkeypatch.setattr(
        app_module,
        "generate_book_preview_pages",
        lambda current_book_id, _pdf_bytes, total_pages: generated.append((current_book_id, total_pages)) or [
            {"page_number": page, "preview_url": f"https://cdn.example/legacy-{page}.webp", "preview_public_id": f"legacy-{page}"}
            for page in range(1, total_pages + 1)
        ],
    )

    first_response = client.post("/admin/books/previews/backfill", headers=auth_headers(admin_token))
    second_response = client.post("/admin/books/previews/backfill", headers=auth_headers(admin_token))
    assert first_response.status_code == 200
    assert first_response.json()["generated_books"] == 1
    assert second_response.status_code == 200
    assert second_response.json()["skipped_books"] == 1
    assert generated == [(book_id, 3)]

    customer_response = client.get(f"/books/{book_id}/preview-page?page=2")
    assert customer_response.status_code == 200
    assert customer_response.json()["preview_url"] == "https://cdn.example/legacy-2.webp"


def test_replacing_a_book_pdf_replaces_persistent_preview_pages(client, app_module, monkeypatch):
    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, _pdf_bytes: {"pdf_url": f"https://example.com/{book_id}.pdf", "pdf_public_id": f"book-{book_id}"},
    )
    generation = {"version": 1}

    def generate(book_id, _pdf_bytes, total_pages):
        return [
            {
                "page_number": page,
                "preview_url": f"https://cdn.example/v{generation['version']}/book-{book_id}-page-{page}.webp",
                "preview_public_id": f"v{generation['version']}-{book_id}-{page}",
            }
            for page in range(1, min(total_pages, app_module.BOOK_PREVIEW_MAX_PAGES) + 1)
        ]

    monkeypatch.setattr(app_module, "generate_book_preview_pages", generate)
    book_id = client.post(
        "/admin/books",
        json={"name": "Replace Preview Book", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    assert client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("first.pdf", build_pdf_bytes(page_count=2), "application/pdf")},
        headers=auth_headers(admin_token),
    ).status_code == 200

    generation["version"] = 2
    assert client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("second.pdf", build_pdf_bytes(page_count=1), "application/pdf")},
        headers=auth_headers(admin_token),
    ).status_code == 200

    page_one = client.get(f"/books/{book_id}/preview-page?page=1", follow_redirects=False)
    page_two = client.get(f"/books/{book_id}/preview-page?page=2", follow_redirects=False)
    assert page_one.status_code == 200
    assert "/v2/" in page_one.json()["preview_url"]
    assert page_two.status_code == 404


def test_book_preview_page_is_limited_without_exposing_pdf(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": f"https://res.cloudinary.com/example/raw/upload/batprint/books/book-{book_id}.pdf",
            "pdf_public_id": f"batprint/books/book-{book_id}.pdf",
        },
    )

    book_id = client.post(
        "/admin/books",
        json={"name": "Limited Preview", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]
    assert client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("preview.pdf", build_pdf_bytes(page_count=6), "application/pdf")},
        headers=auth_headers(admin_token),
    ).status_code == 200

    first_page = client.get(f"/books/{book_id}/preview-page?page=1", follow_redirects=False)
    assert first_page.status_code == 200
    final_page = client.get(f"/books/{book_id}/preview-page?page={app_module.BOOK_PREVIEW_MAX_PAGES}")
    assert final_page.json()["is_last_preview_page"] is True
    assert final_page.json()["has_more_book_pages"] is True
    assert client.get(f"/books/{book_id}/preview-page?page={app_module.BOOK_PREVIEW_MAX_PAGES + 1}").status_code == 404


def test_book_preview_recovers_missing_persisted_pages_for_an_uploaded_pdf(client, app_module, monkeypatch):
    db = app_module.SessionLocal()
    try:
        book = app_module.models.Book(
            name="Recovered Preview",
            year="Y29",
            is_active=True,
            pdf_url="https://res.cloudinary.com/example/raw/upload/batprint/books/recovered.pdf",
            pdf_public_id="batprint/books/recovered",
            page_count=1,
        )
        db.add(book)
        db.commit()
        book_id = book.id
    finally:
        db.close()

    def restore_preview(book, db):
        db.add(app_module.models.BookPreviewPage(
            book_id=book.id,
            page_number=1,
            preview_url="https://res.cloudinary.com/example/image/upload/batprint/book-previews/recovered.webp",
        ))
        db.commit()

    monkeypatch.setattr(app_module, "ensure_persistent_book_preview_pages", restore_preview)
    response = client.get(f"/books/{book_id}/preview-page?page=1")
    assert response.status_code == 200
    assert response.json()["preview_url"].startswith("https://res.cloudinary.com/")


def test_legacy_cloudinary_pdf_url_enables_preview_without_stored_public_id(client, app_module, monkeypatch):
    db = app_module.SessionLocal()
    try:
        book = app_module.models.Book(
            name="Legacy Cloudinary Preview",
            year="Y29",
            is_active=True,
            pdf_url="https://res.cloudinary.com/example/raw/upload/v123/batprint/books/legacy.pdf",
            page_count=1,
        )
        db.add(book)
        db.commit()
        book_id = book.id
    finally:
        db.close()

    monkeypatch.setattr(app_module, "ensure_persistent_book_preview_pages", lambda _book, _db: _db.add(app_module.models.BookPreviewPage(
        book_id=book_id,
        page_number=1,
        preview_url="https://res.cloudinary.com/example/image/upload/batprint/book-previews/legacy.webp",
    )) or _db.commit())
    response = client.get(f"/books/{book_id}/preview-page?page=1")
    assert response.status_code == 200
    public_book = next(item for item in client.get("/books").json() if item["id"] == book_id)
    assert public_book["has_pdf_preview"] is True


def test_invalid_book_pdf_is_rejected_without_changing_existing_pdf(client, app_module, monkeypatch):
    create_admin(app_module)
    mock_book_preview_generation(monkeypatch, app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]

    monkeypatch.setattr(
        app_module,
        "upload_book_pdf_to_cloudinary",
        lambda book_id, pdf_bytes: {
            "pdf_url": "https://res.cloudinary.com/pvf1zpjs/raw/upload/batprint/books/original.pdf",
            "pdf_public_id": "batprint/books/original",
        },
    )

    book_id = client.post(
        "/admin/books",
        json={"name": "Invalid PDF Guard", "year": "Y29"},
        headers=auth_headers(admin_token),
    ).json()["id"]

    valid_upload = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("original.pdf", build_pdf_bytes(page_count=2), "application/pdf")},
        headers=auth_headers(admin_token),
    )
    assert valid_upload.status_code == 200
    assert valid_upload.json()["page_count"] == 2

    invalid_upload = client.post(
        f"/admin/books/{book_id}/pdf",
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
        headers=auth_headers(admin_token),
    )
    assert invalid_upload.status_code == 400
    assert invalid_upload.json()["detail"] in {
        "Please upload a PDF file.",
        "Unable to read this PDF. Please upload a valid PDF.",
    }

    refreshed_book = next(
        book for book in client.get("/admin/books", headers=auth_headers(admin_token)).json()
        if book["id"] == book_id
    )
    assert refreshed_book["has_pdf_preview"] is True
    assert "pdf_url" not in refreshed_book
    assert refreshed_book["page_count"] == 2


def test_custom_pdf_double_price_and_batch_excel_include_filename(client, app_module):
    signup(client, username="custombuyer")
    buyer_token = login(client, username="custombuyer").json()["access_token"]
    pdf_bytes = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"

    quote_response = client.get("/pricing/pdf?total_pages=60&print_type=double")
    assert quote_response.status_code == 200
    assert quote_response.json()["total_price"] == 90.0

    single_quote_response = client.get("/pricing/pdf?total_pages=60&print_type=single")
    assert single_quote_response.status_code == 200
    assert single_quote_response.json()["total_price"] == 120.0

    upload_response = client.post(
        "/api/uploads/pdf",
        data={"total_pages": "60", "print_type": "double", "quantity": "1"},
        files={"file": ("custom-notes.pdf", pdf_bytes, "application/pdf")},
        headers=auth_headers(buyer_token),
    )
    assert upload_response.status_code == 200
    upload_payload = upload_response.json()
    assert upload_payload["calculated_price"] == 90.0
    assert upload_payload["original_filename"] == "custom-notes.pdf"

    cart_response = client.post(
        "/cart/items",
        json={
            "item_type": "pdf",
            "upload_id": upload_payload["id"],
            "stored_filename": upload_payload["stored_filename"],
            "total_pages": 60,
            "print_type": "double",
            "quantity": 1,
        },
        headers=auth_headers(buyer_token),
    )
    assert cart_response.status_code == 200

    order_response = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": "9876543210",
            "alternate_contact_number": "",
        },
        headers=auth_headers(buyer_token),
    )
    assert order_response.status_code == 200
    order_id = order_response.json()["order_id"]

    create_admin(app_module)
    admin_token = login(client, username="adminuser").json()["access_token"]
    assert client.put(
        f"/admin/orders/{order_id}/status?status=approved",
        headers=auth_headers(admin_token),
    ).status_code == 200

    batch_response = client.post(
        "/admin/batches",
        json={"order_ids": [order_id]},
        headers=auth_headers(admin_token),
    )
    assert batch_response.status_code == 200
    batch_id = batch_response.json()["id"]

    printing_export = client.get(
        f"/admin/batches/{batch_id}/printing-excel",
        headers=auth_headers(admin_token),
    )
    assert printing_export.status_code == 200
    printing_rows = read_xlsx_rows(printing_export.content)
    assert "Original File Name" in printing_rows[0]
    custom_print_row = next(row for row in printing_rows[1:] if row[0] == "Custom PDF")
    assert custom_print_row[1] == "custom-notes.pdf"
    assert custom_print_row[2] == "custom-notes.pdf"
    assert custom_print_row[5] == "double"

    delivery_export = client.get(
        f"/admin/batches/{batch_id}/delivery-excel",
        headers=auth_headers(admin_token),
    )
    assert delivery_export.status_code == 200
    delivery_rows = read_xlsx_rows(delivery_export.content)
    assert "Custom PDF File Names" in delivery_rows[0]
    assert delivery_rows[1][3] == "custom-notes.pdf"

def test_legacy_plaintext_password_is_upgraded_on_login(client, app_module):
    db = app_module.SessionLocal()
    try:
        user = app_module.models.User(
            username="legacyuser",
            password_hash="legacy-password",
            role="user",
        )
        db.add(user)
        db.commit()
    finally:
        db.close()

    response = login(client, username="legacyuser", password="legacy-password")
    assert response.status_code == 200
    token = response.json()["access_token"]
    assert token

    db = app_module.SessionLocal()
    try:
        refreshed_user = db.query(app_module.models.User).filter_by(username="legacyuser").first()
        assert refreshed_user is not None
        assert refreshed_user.password_hash != "legacy-password"
        assert app_module.is_password_hashed(refreshed_user.password_hash)
    finally:
        db.close()


# ======================================================================================================
# Admin payment verification: pending queue, search, approve / reject, duplicates, privacy
# ======================================================================================================
INTERNAL_ORDER_FIELDS = {
    "fraud_flag",
    "verification_notes",
    "admin_notes",
    "rejection_reason",
    "rejected_by",
    "rejected_at",
    "verified_by",
    "verified_at",
    "vendor_total_cost",
    "profit",
}


def place_order(client, username, *, contact="9876543210", name="Abhi"):
    """Sign up a customer, add the first seeded book to the cart and create the (unpaid) order."""
    signup(client, username=username)
    token = login(client, username=username).json()["access_token"]
    book = client.get("/books", headers=auth_headers(token)).json()[0]
    option = book["options"][0]
    added = client.post(
        "/cart/items",
        json={
            "item_type": "book",
            "book_id": book["id"],
            "mode": option["mode"],
            "print_type": option["print_type"],
            "quantity": 1,
        },
        headers=auth_headers(token),
    )
    assert added.status_code == 200, added.text
    created = client.post(
        "/orders",
        json={
            "delivery_type": "hostel",
            "hostel_name": "Himalaya",
            "contact_number": contact,
            "alternate_contact_number": "",
            "user_name": name,
        },
        headers=auth_headers(token),
    )
    assert created.status_code == 200, created.text
    return token, created.json()["order_id"]


def submit_payment(client, token, order_id, utr, transaction_id=None):
    body = {"order_id": order_id, "utr_number": utr}
    if transaction_id:
        body["transaction_id"] = transaction_id
    return client.post("/payment/submit-verification", json=body, headers=auth_headers(token))


def submitted_order(client, username, utr, transaction_id, **kwargs):
    token, order_id = place_order(client, username, **kwargs)
    response = submit_payment(client, token, order_id, utr, transaction_id)
    assert response.status_code == 200, response.text
    return token, order_id


def admin_headers(client, app_module):
    create_admin(app_module)
    return auth_headers(login(client, username="adminuser").json()["access_token"])


def list_payments(client, headers, **params):
    response = client.get("/admin/payments", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_submitted_payment_appears_in_pending_with_amount_and_details(client, app_module):
    token, order_id = submitted_order(client, "pendingbuyer", "UTR900000001", "TXN900000001", name="Priya")
    abandoned_token, _abandoned_id = place_order(client, "abandoned", contact="9000000001", name="Ravi")
    headers = admin_headers(client, app_module)

    data = list_payments(client, headers, status="pending")
    assert data["total"] == 1
    assert data["counts"] == {"pending": 1, "approved": 0, "rejected": 0}
    record = data["items"][0]
    assert record["order_id"] == order_id
    assert record["order_ref"] == f"BP{order_id}"
    assert record["category"] == "pending"
    assert record["customer"]["name"] == "Priya"
    assert record["customer"]["phone"] == "9876543210"
    assert record["payment"] == {"utr": "UTR900000001", "transaction_id": "TXN900000001", "method": "UPI"}
    my_order = client.get("/my-orders", headers=auth_headers(token)).json()[0]
    assert record["amount"] == my_order["total_amount"] > 0
    assert record["items"] and record["items"][0]["name"]
    assert record["delivery"]["hostel"] == "Himalaya"
    assert record["submitted_at"] and record["submitted_at"].endswith("+00:00")
    assert [event["event"] for event in record["history"]] == ["submitted"]
    # An order whose customer never submitted payment details is not a payment awaiting verification.
    assert all(item["order_id"] != _abandoned_id for item in data["items"])


def test_admin_search_by_utr_is_exact_and_case_insensitive(client, app_module):
    _, first = submitted_order(client, "searchone", "UTR123456789012", "TXN111111", name="Abhi")
    _, second = submitted_order(client, "searchtwo", "UTR123456789099", "TXN222222", name="Sana", contact="9111111111")
    headers = admin_headers(client, app_module)

    exact = list_payments(client, headers, status="all", q="utr123456789012", search_by="utr")
    assert [item["order_id"] for item in exact["items"]] == [first]
    assert exact["search"] == {"by": "utr", "q": "utr123456789012", "match": "exact"}
    assert exact["items"][0]["payment"]["utr"] == "UTR123456789012"

    # A partial UTR must not return unrelated records.
    assert list_payments(client, headers, status="all", q="UTR1234567890", search_by="utr")["total"] == 0
    missing = list_payments(client, headers, status="all", q="000000000000", search_by="utr")
    assert missing["total"] == 0 and missing["items"] == []


def test_admin_search_by_transaction_phone_name_and_order_id(client, app_module):
    _, first = submitted_order(client, "lookupone", "UTR500000001", "TXNALPHA01", name="Abhi", contact="9999912345")
    _, second = submitted_order(client, "lookuptwo", "UTR500000002", "TXNBETA002", name="Sana", contact="9888800000")
    headers = admin_headers(client, app_module)

    by_txn = list_payments(client, headers, status="all", q="txnalpha01", search_by="transaction_id")
    assert [item["order_id"] for item in by_txn["items"]] == [first]

    by_phone = list_payments(client, headers, status="all", q="99999", search_by="phone")
    assert [item["order_id"] for item in by_phone["items"]] == [first]
    assert by_phone["search"]["match"] == "contains"
    short = client.get("/admin/payments", params={"status": "all", "q": "99", "search_by": "phone"}, headers=headers)
    assert short.status_code == 400 and short.json()["detail"] == "Enter at least 3 digits of the phone number."

    by_name = list_payments(client, headers, status="all", q="SAN", search_by="name")
    assert [item["order_id"] for item in by_name["items"]] == [second]

    by_order = list_payments(client, headers, status="all", q=f"BP{first}", search_by="order_id")
    assert [item["order_id"] for item in by_order["items"]] == [first]
    assert list_payments(client, headers, status="all", q="not-an-id", search_by="order_id")["total"] == 0


def test_admin_payment_list_paginates_and_validates_filters(client, app_module):
    for index in range(3):
        submitted_order(client, f"pageuser{index}", f"UTR70000000{index}", f"TXN70000000{index}", contact=f"90000000{index}0")
    headers = admin_headers(client, app_module)

    first_page = list_payments(client, headers, status="pending", page=1, page_size=2)
    second_page = list_payments(client, headers, status="pending", page=2, page_size=2)
    assert (first_page["total"], first_page["pages"], len(first_page["items"])) == (3, 2, 2)
    assert len(second_page["items"]) == 1
    # Oldest submission first, so the longest-waiting payment is checked first.
    assert first_page["items"][0]["payment"]["utr"] == "UTR700000000"

    assert client.get("/admin/payments", params={"status": "bogus"}, headers=headers).status_code == 400
    assert client.get("/admin/payments", params={"search_by": "bogus"}, headers=headers).status_code == 400
    bad_range = client.get(
        "/admin/payments", params={"date_from": "2026-02-02", "date_to": "2026-01-01"}, headers=headers
    )
    assert bad_range.status_code == 400
    assert list_payments(client, headers, status="pending", date_from="2000-01-01", date_to="2000-01-02")["total"] == 0


def test_approving_payment_preserves_evidence_and_feeds_existing_batch_flow(client, app_module):
    token, order_id = submitted_order(client, "approvebuyer", "UTR610000001", "TXN610000001")
    headers = admin_headers(client, app_module)
    before = list_payments(client, headers, status="pending")["items"][0]

    response = client.post(f"/admin/payments/{order_id}/approve", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    payment = body["payment"]
    assert body["message"] == "Payment approved."
    assert payment["category"] == "approved" and payment["order_status"] == "approved"
    assert payment["verified_by"] == "adminuser" and payment["verified_at"]
    # Nothing the customer submitted changes, and the original submission time is kept.
    for key in ("amount", "payment", "customer", "delivery", "submitted_at"):
        assert payment[key] == before[key]
    assert [event["event"] for event in payment["history"]] == ["submitted", "approved"]
    assert body["order"]["status"] == "approved" and body["order"]["batch_ref_id"] is None

    counts = list_payments(client, headers, status="approved")["counts"]
    assert counts == {"pending": 0, "approved": 1, "rejected": 0}
    assert client.get("/my-orders", headers=auth_headers(token)).json()[0]["status"] == "approved"

    # Approval must NOT create a batch, but the order is now eligible for the existing batch workflow.
    assert client.get("/admin/batches", headers=headers).json() == []
    admin_order = next(order for order in client.get("/admin/orders", headers=headers).json() if order["id"] == order_id)
    assert admin_order["status"] == "approved" and admin_order["batch_ref_id"] is None
    batch = client.post("/admin/batches", json={"order_ids": [order_id]}, headers=headers)
    assert batch.status_code == 200, batch.text
    assert list_payments(client, headers, status="approved")["items"][0]["order_status"] == "batched"


def test_rejecting_payment_keeps_record_reason_and_evidence_searchable(client, app_module):
    token, order_id = submitted_order(client, "rejectbuyer", "UTR620000001", "TXN620000001", name="Kiran")
    headers = admin_headers(client, app_module)
    before = list_payments(client, headers, status="pending")["items"][0]

    response = client.post(
        f"/admin/payments/{order_id}/reject",
        json={"reason": "UTR not found", "notes": "Checked the bank app, nothing for this amount."},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    payment = response.json()["payment"]
    assert payment["category"] == "rejected"
    assert payment["rejection_reason"] == "UTR not found"
    assert payment["admin_notes"] == "Checked the bank app, nothing for this amount."
    assert payment["rejected_by"] == "adminuser" and payment["rejected_at"]
    assert payment["verified_at"] is None
    for key in ("amount", "payment", "customer", "delivery", "submitted_at", "items"):
        assert payment[key] == before[key]
    assert [event["event"] for event in payment["history"]] == ["submitted", "rejected"]
    assert payment["history"][1]["reason"] == "UTR not found"

    # The record stays visible and searchable by every identifier.
    rejected = list_payments(client, headers, status="rejected")
    assert rejected["total"] == 1 and rejected["counts"]["rejected"] == 1
    for search_by, term in (("utr", "utr620000001"), ("transaction_id", "TXN620000001"), ("name", "kira"), ("phone", "98765"), ("order_id", str(order_id))):
        found = list_payments(client, headers, status="all", q=term, search_by=search_by)
        assert [item["order_id"] for item in found["items"]] == [order_id], search_by
    detail = client.get(f"/admin/payments/{order_id}", headers=headers)
    assert detail.status_code == 200 and detail.json()["rejection_reason"] == "UTR not found"

    # Rejection must not delete the order, and it cannot enter the print workflow.
    assert any(order["id"] == order_id for order in client.get("/admin/orders", headers=headers).json())
    assert client.post("/admin/batches", json={"order_ids": [order_id]}, headers=headers).status_code == 400


def test_reject_requires_a_known_reason_and_a_note_for_other(client, app_module):
    _, order_id = submitted_order(client, "reasonbuyer", "UTR630000001", "TXN630000001")
    headers = admin_headers(client, app_module)

    unknown = client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Because"}, headers=headers)
    assert unknown.status_code == 422 and unknown.json()["detail"] == "Choose a rejection reason"
    other = client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Other"}, headers=headers)
    assert other.status_code == 422 and other.json()["detail"] == "Please add a note explaining the reason."
    assert client.post(f"/admin/payments/{order_id}/reject", json={}, headers=headers).status_code == 422
    assert list_payments(client, headers, status="pending")["total"] == 1  # nothing was decided

    ok = client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Other", "notes": "Amount mismatch"}, headers=headers)
    assert ok.status_code == 200 and ok.json()["payment"]["admin_notes"] == "Amount mismatch"


def test_suspicious_rejection_flags_order_for_review(client, app_module):
    _, order_id = submitted_order(client, "suspiciousbuyer", "UTR640000001", "TXN640000001")
    headers = admin_headers(client, app_module)

    client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Suspicious payment"}, headers=headers)
    record = client.get(f"/admin/payments/{order_id}", headers=headers).json()
    assert record["flagged_for_review"] is True and record["category"] == "rejected"


def test_second_admin_action_on_same_payment_is_refused(client, app_module):
    _, order_id = submitted_order(client, "conflictbuyer", "UTR650000001", "TXN650000001")
    headers = admin_headers(client, app_module)

    assert client.post(f"/admin/payments/{order_id}/approve", headers=headers).status_code == 200
    conflicting = client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Payment not received"}, headers=headers)
    assert conflicting.status_code == 409
    assert conflicting.json()["detail"] == "This payment has already been verified."
    repeat = client.post(f"/admin/payments/{order_id}/approve", headers=headers)
    assert repeat.status_code == 409 and repeat.json()["detail"] == "This payment has already been verified."
    # The legacy status endpoint shares the same guard.
    legacy = client.put(f"/admin/orders/{order_id}/status?status=rejected", headers=headers)
    assert legacy.status_code == 409

    record = client.get(f"/admin/payments/{order_id}", headers=headers).json()
    assert record["category"] == "approved" and record["rejected_at"] is None and record["rejection_reason"] is None

    assert client.post("/admin/payments/999999/approve", headers=headers).json()["detail"] == "Payment not found."
    assert client.get("/admin/payments/999999", headers=headers).status_code == 404


def test_payment_decision_only_succeeds_once_when_state_changes_underneath(client, app_module):
    """Simulates the stale-tab case: the order is decided by someone else between load and click."""
    _, order_id = submitted_order(client, "staletab", "UTR660000001", "TXN660000001")
    headers = admin_headers(client, app_module)

    db = app_module.SessionLocal()
    try:
        admin = db.query(app_module.models.User).filter_by(username="adminuser").first()
        first = app_module.record_payment_decision(db, order_id, "approved", admin)
        assert first.status == "approved"
        try:
            app_module.record_payment_decision(db, order_id, "rejected", admin, reason="Other", notes="late")
        except app_module.HTTPException as error:
            assert error.status_code == 409
        else:
            raise AssertionError("second decision must not succeed")
        db.expire_all()
        final = db.query(app_module.models.Order).filter_by(id=order_id).first()
        assert (final.status, final.rejected_at, final.rejection_reason) == ("approved", None, None)
    finally:
        db.close()


def test_duplicate_utr_is_rejected_without_a_second_payment_record(client, app_module):
    _, first_order = submitted_order(client, "dupone", "UTR670000001", "TXN670000001")
    token, second_order = place_order(client, "duptwo", contact="9123456780")
    headers = admin_headers(client, app_module)

    # Same UTR in a different case is still the same UTR.
    duplicate = submit_payment(client, token, second_order, "utr670000001", "TXN670000099")
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "This UTR has already been submitted."

    payments = list_payments(client, headers, status="all")
    assert payments["total"] == 1 and payments["items"][0]["order_id"] == first_order
    second_record = client.get(f"/admin/payments/{second_order}", headers=headers).json()
    assert second_record["payment"] == {"utr": None, "transaction_id": None, "method": "UPI"}
    assert second_record["category"] == "pending"  # still waiting for details, never counted as a submission
    # Both orders are flagged for review (neutral wording), and the customer can retry with the right UTR.
    assert second_record["flagged_for_review"] is True and "Flagged for review" in second_record["review_note"]
    assert client.get(f"/admin/payments/{first_order}", headers=headers).json()["flagged_for_review"] is True
    retry = submit_payment(client, token, second_order, "UTR670000002", "TXN670000002")
    assert retry.status_code == 200
    assert list_payments(client, headers, status="pending")["total"] == 2


def test_duplicate_transaction_id_is_rejected(client, app_module):
    submitted_order(client, "txnone", "UTR680000001", "TXN680000001")
    token, second_order = place_order(client, "txntwo", contact="9123456781")
    headers = admin_headers(client, app_module)

    duplicate = submit_payment(client, token, second_order, "UTR680000002", "txn680000001")
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "This transaction ID has already been submitted."
    assert list_payments(client, headers, status="all")["total"] == 1

    # Transaction ID is optional: two orders without one must not collide.
    third_token, third_order = place_order(client, "txnthree", contact="9123456782")
    fourth_token, fourth_order = place_order(client, "txnfour", contact="9123456783")
    assert submit_payment(client, third_token, third_order, "UTR680000003").status_code == 200
    assert submit_payment(client, fourth_token, fourth_order, "UTR680000004").status_code == 200


def test_rejected_utr_stays_reserved_and_rejected_order_cannot_be_overwritten(client, app_module):
    token, rejected_order = submitted_order(client, "reserveone", "UTR690000001", "TXN690000001")
    other_token, other_order = place_order(client, "reservetwo", contact="9123456784")
    headers = admin_headers(client, app_module)
    client.post(f"/admin/payments/{rejected_order}/reject", json={"reason": "Payment not received"}, headers=headers)

    reused = submit_payment(client, other_token, other_order, "UTR690000001", "TXN690000009")
    assert reused.status_code == 409 and reused.json()["detail"] == "This UTR has already been submitted."

    overwrite = submit_payment(client, token, rejected_order, "UTR690000777", "TXN690000777")
    assert overwrite.status_code == 409
    record = client.get(f"/admin/payments/{rejected_order}", headers=headers).json()
    assert record["payment"]["utr"] == "UTR690000001" and record["category"] == "rejected"

    approved_token, approved_order = submitted_order(client, "reservethree", "UTR690000003", "TXN690000003", contact="9123456785")
    client.post(f"/admin/payments/{approved_order}/approve", headers=headers)
    too_late = submit_payment(client, approved_token, approved_order, "UTR690000888", "TXN690000888")
    assert too_late.status_code == 409 and too_late.json()["detail"] == "This payment has already been verified."


def test_database_rejects_duplicate_references_even_if_the_application_check_is_bypassed(client, app_module, monkeypatch):
    _, _first_order = submitted_order(client, "raceone", "UTR695000001", "TXN695000001")
    token, second_order = place_order(client, "racetwo", contact="9123456786")

    real_check = app_module._find_duplicate_payment_reference
    calls = {"count": 0}

    def check_that_misses_the_race(*args, **kwargs):
        calls["count"] += 1
        return None if calls["count"] == 1 else real_check(*args, **kwargs)

    monkeypatch.setattr(app_module, "_find_duplicate_payment_reference", check_that_misses_the_race)
    response = submit_payment(client, token, second_order, "UTR695000001", "TXN695000002")
    assert response.status_code == 409
    assert response.json()["detail"] == "This UTR has already been submitted."

    db = app_module.SessionLocal()
    try:
        stored = db.query(app_module.models.Order).filter_by(id=second_order).first()
        assert not stored.utr_number and stored.status == "pending_verification"
        assert db.query(app_module.models.Order).filter(app_module.func.lower(app_module.models.Order.utr_number) == "utr695000001").count() == 1
    finally:
        db.close()


def test_unique_index_creation_never_blocks_startup_when_old_duplicates_exist(client, app_module):
    engine = app_module.get_engine()
    with engine.begin() as connection:
        connection.execute(app_module.text("DROP INDEX IF EXISTS ix_orders_utr_number_unique"))

    _, first = place_order(client, "legacyone", contact="9123456787")
    _, second = place_order(client, "legacytwo", contact="9123456788")
    db = app_module.SessionLocal()
    try:
        for order_id in (first, second):
            order = db.query(app_module.models.Order).filter_by(id=order_id).first()
            order.utr = order.utr_number = "LEGACYDUP001"
        db.commit()

        app_module.ensure_payment_reference_indexes(engine)  # must not raise

        catalog = (
            "SELECT indexname FROM pg_indexes WHERE indexname = 'ix_orders_utr_number_unique'"
            if engine.dialect.name == "postgresql"
            else "SELECT name FROM sqlite_master WHERE type='index' AND name='ix_orders_utr_number_unique'"
        )
        with engine.connect() as connection:
            index = connection.execute(app_module.text(catalog)).first()
        assert index is None  # skipped, with existing data untouched
        assert db.query(app_module.models.Order).filter_by(utr_number="LEGACYDUP001").count() == 2
    finally:
        db.close()


def test_customer_endpoints_never_expose_internal_verification_data(client, app_module):
    token, order_id = place_order(client, "privatebuyer", contact="9123456789")
    submission = submit_payment(client, token, order_id, "UTR699000001", "TXN699000001")
    assert INTERNAL_ORDER_FIELDS.isdisjoint(submission.json()["order"])

    headers = admin_headers(client, app_module)
    client.post(
        f"/admin/payments/{order_id}/reject",
        json={"reason": "Suspicious payment", "notes": "internal: matches a known scam pattern"},
        headers=headers,
    )
    mine = client.get("/my-orders", headers=auth_headers(token)).json()[0]
    assert mine["status"] == "rejected"
    assert INTERNAL_ORDER_FIELDS.isdisjoint(mine)
    assert "couldn't verify this payment" in mine["status_message"]
    assert "Suspicious" not in str(mine) and "scam" not in str(mine)
    assert mine["utr_number"] == "UTR699000001"  # the customer's own submission is still theirs to see

    # Delivery staff are not admins: they must not receive review data either.
    create_delivery_user(app_module)
    delivery_token = login(client, username="deliveryuser").json()["access_token"]
    assert client.get("/admin/payments", headers=auth_headers(delivery_token)).status_code == 403
    delivery_orders = client.get("/delivery/orders", headers=auth_headers(delivery_token))
    assert delivery_orders.status_code == 200
    for order in delivery_orders.json():
        assert {"fraud_flag", "verification_notes", "admin_notes", "rejection_reason"}.isdisjoint(order)
    db = app_module.SessionLocal()
    try:
        stored = db.query(app_module.models.Order).filter_by(id=order_id).first()
        serialized = app_module.serialize_delivery_order(stored)
        assert {"fraud_flag", "verification_notes", "admin_notes", "rejection_reason", "rejected_by"}.isdisjoint(serialized)
    finally:
        db.close()


def test_customers_and_anonymous_users_cannot_use_admin_payment_endpoints(client, app_module):
    token, order_id = submitted_order(client, "nosy", "UTR698000001", "TXN698000001")
    customer = auth_headers(token)

    assert client.get("/admin/payments", headers=customer).status_code == 403
    assert client.get(f"/admin/payments/{order_id}", headers=customer).status_code == 403
    assert client.post(f"/admin/payments/{order_id}/approve", headers=customer).status_code == 403
    assert client.post(f"/admin/payments/{order_id}/reject", json={"reason": "Other", "notes": "x"}, headers=customer).status_code == 403
    assert client.get("/admin/payments").status_code == 401
    assert client.post(f"/admin/payments/{order_id}/approve").status_code == 401
    # Nothing was changed by the refused requests.
    admin = admin_headers(client, app_module)
    assert list_payments(client, admin, status="pending")["total"] == 1


def test_payment_verification_excel_includes_date_and_core_columns(client, app_module):
    submitted_order(client, "exceluser", "UTR697000001", "TXN697000001", name="Meena")
    headers = admin_headers(client, app_module)

    response = client.get("/admin/payment-verification-excel", headers=headers)
    assert response.status_code == 200
    rows = read_xlsx_rows(response.content)
    header = list(rows[0])
    for column in ("Name", "Phone", "Amount", "UTR", "Transaction ID", "Status", "Order ID", "Date"):
        assert column in header, column
    row = dict(zip(header, rows[1]))
    assert row["Name"] == "Meena" and row["UTR"] == "UTR697000001" and row["Transaction ID"] == "TXN697000001"
    assert row["Date"]


# ======================================================================================================
# Refer & Earn: codes, attribution, reward eligibility, wallet ledger and wallet spending
# ======================================================================================================
def configure_referrals(client, headers, **overrides):
    body = {
        "enabled": True,
        "reward_amount": 20,
        "min_order_amount": 0,
        "max_reward_per_user": 0,
        "eligible_status": "approved",
        "wallet_enabled": True,
        "wallet_only_orders": False,
    }
    body.update(overrides)
    response = client.put("/admin/referral-config", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def register_customer(client, username, referral_code=None):
    body = {"username": username, "password": "Strongpass123!"}
    if referral_code is not None:
        body["referral_code"] = referral_code
    response = client.post("/signup", json=body)
    assert response.status_code == 200, response.text
    return login(client, username=username).json()["access_token"]


def add_first_book_to_cart(client, token):
    book = client.get("/books", headers=auth_headers(token)).json()[0]
    option = book["options"][0]
    response = client.post(
        "/cart/items",
        json={"item_type": "book", "book_id": book["id"], "mode": option["mode"], "print_type": option["print_type"], "quantity": 1},
        headers=auth_headers(token),
    )
    assert response.status_code == 200, response.text


def create_order_for(client, token, contact="9876543210", **extra):
    payload = {
        "delivery_type": "hostel",
        "hostel_name": "Himalaya",
        "contact_number": contact,
        "alternate_contact_number": "",
        "user_name": "Abhi",
        **extra,
    }
    return client.post("/orders", json=payload, headers=auth_headers(token))


def referral_code_of(client, token):
    return client.get("/referrals/me", headers=auth_headers(token)).json()["code"]


def wallet_of(client, token):
    response = client.get("/wallet/balance", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def referred_customer_order(client, referral_code, username, utr, contact):
    """A friend signs up with a referral code, places an order and submits payment details."""
    token = register_customer(client, username, referral_code)
    add_first_book_to_cart(client, token)
    created = create_order_for(client, token, contact=contact)
    assert created.status_code == 200, created.text
    order_id = created.json()["order_id"]
    assert submit_payment(client, token, order_id, utr, f"TXN{utr}").status_code == 200
    return token, order_id


def approve(client, headers, order_id):
    response = client.post(f"/admin/payments/{order_id}/approve", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def reward_transactions(app_module, user_id):
    db = app_module.SessionLocal()
    try:
        return (
            db.query(app_module.models.WalletTransaction)
            .filter_by(user_id=user_id, type="referral_reward")
            .all()
        )
    finally:
        db.close()


def user_id_of(app_module, username):
    db = app_module.SessionLocal()
    try:
        return db.query(app_module.models.User).filter_by(username=username).first().id
    finally:
        db.close()


def test_referral_reward_is_credited_only_after_admin_approves_the_referred_order(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=20)
    referrer = register_customer(client, "referrer")
    overview = client.get("/referrals/me", headers=auth_headers(referrer)).json()
    code = overview["code"]
    assert code.startswith("REFE") and len(code) >= 8
    assert overview["link"].endswith(f"/refer/{code}")  # uses the configured production domain
    assert overview["program"]["reward_amount"] == 20 and overview["program"]["enabled"] is True
    assert overview["share_message"].startswith("Join BatPrint")
    assert client.get("/referrals/me", headers=auth_headers(referrer)).json()["code"] == code  # persistent

    # Signing up with the link, ordering and submitting a UTR earn nothing yet.
    friend, order_id = referred_customer_order(client, code, "friendone", "UTR800000001", "9123400001")
    assert wallet_of(client, referrer)["available"] == 0
    history = client.get("/referrals/my-history", headers=auth_headers(referrer)).json()
    assert history["total"] == 1
    assert history["items"][0]["status"] == "pending" and history["items"][0]["reward_amount"] is None
    assert wallet_of(client, referrer)["pending_rewards"] == 20  # on the way, but not spendable

    approve(client, headers, order_id)

    wallet = wallet_of(client, referrer)
    assert wallet["available"] == 20 and wallet["total_earned"] == 20 and wallet["pending_rewards"] == 0
    overview = client.get("/referrals/me", headers=auth_headers(referrer)).json()
    assert overview["stats"]["successful_referrals"] == 1 and overview["stats"]["total_earned"] == 20
    item = client.get("/referrals/my-history", headers=auth_headers(referrer)).json()["items"][0]
    assert item["status"] == "rewarded" and item["reward_amount"] == 20 and item["order_ref"] == f"BP{order_id}"
    assert item["referred"] == "fr***"  # masked, and no contact / payment details
    assert {"phone", "utr", "transaction_id", "username", "contact_number"}.isdisjoint(item)

    ledger = client.get("/wallet/transactions", headers=auth_headers(referrer)).json()["items"]
    assert len(ledger) == 1 and ledger[0]["label"] == "Referral reward" and ledger[0]["amount"] == 20
    assert ledger[0]["direction"] == "credit" and ledger[0]["txn_ref"].startswith("WT-")

    admin_rows = client.get("/admin/referrals", headers=headers).json()
    row = admin_rows["items"][0]
    assert row["status"] == "rewarded" and row["reward_amount"] == 20 and row["wallet_txn_ref"] == ledger[0]["txn_ref"]
    assert row["order"]["status"] == "approved" and row["referrer"]["username"] == "referrer"
    assert admin_rows["counts"]["rewarded"] == 1 and admin_rows["total_credited"] == 20


def test_reward_is_never_credited_twice(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=25)
    referrer = register_customer(client, "dupreferrer")
    _, order_id = referred_customer_order(client, referral_code_of(client, referrer), "dupfriend", "UTR810000001", "9123400002")

    approve(client, headers, order_id)
    assert client.post(f"/admin/payments/{order_id}/approve", headers=headers).status_code == 409  # repeated request
    assert client.put(f"/admin/orders/{order_id}/status?status=approved", headers=headers).status_code == 409

    db = app_module.SessionLocal()
    try:
        order = db.query(app_module.models.Order).filter_by(id=order_id).first()
        app_module.evaluate_referral_reward(db, order)  # processing the same qualifying order again
        app_module.evaluate_referral_reward(db, order)
        db.commit()
    finally:
        db.close()
    assert len(reward_transactions(app_module, user_id_of(app_module, "dupreferrer"))) == 1
    assert wallet_of(client, referrer)["available"] == 25

    # The ledger itself refuses a second entry with the same idempotency key.
    db = app_module.SessionLocal()
    try:
        referrer_id = user_id_of(app_module, "dupreferrer")
        db.add(app_module.models.WalletTransaction(txn_ref="WT-DUP-1", user_id=referrer_id, amount_paise=100, direction="credit", type="referral_reward", status="posted", idempotency_key="reward:99999"))
        db.commit()
        db.add(app_module.models.WalletTransaction(txn_ref="WT-DUP-2", user_id=referrer_id, amount_paise=100, direction="credit", type="referral_reward", status="posted", idempotency_key="reward:99999"))
        try:
            db.commit()
        except app_module.IntegrityError:
            db.rollback()
        else:
            raise AssertionError("duplicate idempotency key must be rejected by the database")
    finally:
        db.close()


def test_self_referral_and_unusable_codes_are_not_attributed(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers)
    selfish = register_customer(client, "selfref")
    code = referral_code_of(client, selfish)

    db = app_module.SessionLocal()
    try:
        user = db.query(app_module.models.User).filter_by(username="selfref").first()
        assert app_module.attribute_referral(db, user, code) is None  # own code, own account
        assert db.query(app_module.models.Referral).count() == 0
    finally:
        db.close()

    register_customer(client, "badcode", "NOSUCHCODE")  # signup still works, nothing attributed
    register_customer(client, "junkcode", "not a code!")
    assert client.get("/referrals/me", headers=auth_headers(selfish)).json()["stats"]["total_referrals"] == 0

    # A second account that orders with the referrer's own phone number is held for review, never auto-rewarded.
    add_first_book_to_cart(client, selfish)
    assert create_order_for(client, selfish, contact="9111100000").status_code == 200
    _, order_id = referred_customer_order(client, code, "sockpuppet", "UTR820000001", "9111100000")
    approve(client, headers, order_id)
    assert wallet_of(client, selfish)["available"] == 0
    row = client.get("/admin/referrals", headers=headers).json()["items"][0]
    assert row["status"] == "eligible" and "contact number" in row["review_note"]
    assert client.get("/referrals/my-history", headers=auth_headers(selfish)).json()["items"][0]["status"] == "eligible"

    rejected = client.post(f"/admin/referrals/{row['id']}/review", json={"action": "reject", "reason": "Same person"}, headers=headers)
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert rejected.json()["reviewed_by"] == "adminuser"
    again = client.post(f"/admin/referrals/{row['id']}/review", json={"action": "reject", "reason": "Same person"}, headers=headers)
    assert again.status_code == 409


def test_referral_signup_is_ignored_while_the_programme_is_off(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, enabled=False, reward_amount=20)
    referrer = register_customer(client, "offreferrer")
    code = referral_code_of(client, referrer)
    assert client.post("/referrals/validate", json={"code": code}).json() == {"valid": False}

    register_customer(client, "offfriend", code)
    assert client.get("/referrals/me", headers=auth_headers(referrer)).json()["stats"]["total_referrals"] == 0

    configure_referrals(client, headers)
    assert client.post("/referrals/validate", json={"code": code}).json() == {"valid": True}
    assert client.post("/referrals/validate", json={"code": "NOPE1234"}).json() == {"valid": False}


def test_wallet_balance_reduces_the_order_and_is_only_spent_when_payment_is_approved(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=80)
    referrer = register_customer(client, "spender")
    _, friend_order = referred_customer_order(client, referral_code_of(client, referrer), "spendfriend", "UTR830000001", "9123400003")
    approve(client, headers, friend_order)
    assert wallet_of(client, referrer)["available"] == 80

    add_first_book_to_cart(client, referrer)
    preview = client.post("/cart/wallet/preview", json={"wallet_amount": 50}, headers=auth_headers(referrer)).json()
    total = preview["subtotal"]
    assert preview["wallet_applied"] == 50 and preview["payable"] == round(total - 50, 2) and preview["wallet_available"] == 80
    assert wallet_of(client, referrer)["available"] == 80  # a preview reserves nothing

    too_much = create_order_for(client, referrer, wallet_amount=90)
    assert too_much.status_code == 400 and too_much.json()["detail"] == "You only have ₹80 of referral balance available."
    created = create_order_for(client, referrer, wallet_amount=50)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["wallet_amount"] == 50 and body["total_amount"] == round(total - 50, 2) and body["wallet_only"] is False
    order_id = body["order_id"]
    assert wallet_of(client, referrer)["available"] == 80  # not deducted merely because an order exists

    assert submit_payment(client, referrer, order_id, "UTR830000002", "TXN830000002").status_code == 200
    held = wallet_of(client, referrer)
    assert held["available"] == 30 and held["total_spent"] == 50  # held: can't be spent twice

    approve(client, headers, order_id)
    after = wallet_of(client, referrer)
    assert after["available"] == 30 and after["total_spent"] == 50
    ledger = client.get("/wallet/transactions", headers=auth_headers(referrer)).json()["items"]
    spend = next(item for item in ledger if item["type"] == "order_spend")
    assert spend["direction"] == "debit" and spend["amount"] == 50 and spend["status"] == "posted"
    assert spend["order_ref"] == f"BP{order_id}"
    mine = next(order for order in client.get("/my-orders", headers=auth_headers(referrer)).json() if order["id"] == order_id)
    assert mine["wallet_amount"] == 50 and mine["total_amount"] == round(total - 50, 2)
    admin_view = client.get(f"/admin/payments/{order_id}", headers=headers).json()
    assert admin_view["wallet_amount"] == 50 and admin_view["amount"] == round(total - 50, 2)


def test_wallet_money_cannot_be_double_spent_and_is_returned_when_payment_is_rejected(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=80)
    referrer = register_customer(client, "doublespender")
    _, friend_order = referred_customer_order(client, referral_code_of(client, referrer), "doublefriend", "UTR840000001", "9123400004")
    approve(client, headers, friend_order)

    add_first_book_to_cart(client, referrer)
    first = create_order_for(client, referrer, wallet_amount=60).json()["order_id"]
    second = create_order_for(client, referrer, wallet_amount=50).json()["order_id"]  # both look affordable (80)
    assert first != second

    assert submit_payment(client, referrer, first, "UTR840000002", "TXN840000002").status_code == 200
    assert wallet_of(client, referrer)["available"] == 20
    blocked = submit_payment(client, referrer, second, "UTR840000003", "TXN840000003")
    assert blocked.status_code == 409 and "referral balance has changed" in blocked.json()["detail"]
    assert wallet_of(client, referrer)["available"] == 20  # the second order took nothing
    db = app_module.SessionLocal()
    try:
        assert db.query(app_module.models.WalletTransaction).filter_by(type="order_spend").count() == 1
        assert not db.query(app_module.models.Order).filter_by(id=second).first().utr_number
    finally:
        db.close()

    rejected = client.post(f"/admin/payments/{first}/reject", json={"reason": "Payment not received"}, headers=headers)
    assert rejected.status_code == 200
    assert wallet_of(client, referrer)["available"] == 80  # the held money came back
    ledger = client.get("/wallet/transactions", headers=auth_headers(referrer)).json()["items"]
    released = next(item for item in ledger if item["type"] == "order_spend")
    assert released["status"] == "released" and released["status_label"] == "Returned to your balance"


def test_wallet_only_order_policy_and_fulfilment(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=500, wallet_only_orders=False)
    referrer = register_customer(client, "freeorder")
    _, friend_order = referred_customer_order(client, referral_code_of(client, referrer), "freefriend", "UTR850000001", "9123400005")
    approve(client, headers, friend_order)
    assert wallet_of(client, referrer)["available"] == 500

    add_first_book_to_cart(client, referrer)
    total = client.get("/cart", headers=auth_headers(referrer)).json()["total_amount"]
    refused = create_order_for(client, referrer, wallet_amount=total)
    assert refused.status_code == 400 and "whole order" in refused.json()["detail"]  # admin has not allowed it
    assert create_order_for(client, referrer, wallet_amount=total + 1).status_code == 400  # more than the order

    configure_referrals(client, headers, reward_amount=500, wallet_only_orders=True)
    created = create_order_for(client, referrer, wallet_amount=total)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["wallet_only"] is True and body["total_amount"] == 0 and body["order"]["wallet_amount"] == total
    order_id = body["order_id"]

    # There is no UTR, so the wallet confirmation replaces it - and only for orders the wallet fully covers.
    assert wallet_of(client, referrer)["available"] == 500
    confirmed = client.post("/payment/confirm-wallet-order", json={"order_id": order_id}, headers=auth_headers(referrer))
    assert confirmed.status_code == 200 and confirmed.json()["success"] is True
    assert client.post("/payment/confirm-wallet-order", json={"order_id": order_id}, headers=auth_headers(referrer)).status_code == 200
    assert wallet_of(client, referrer)["available"] == round(500 - total, 2)  # held once, not twice
    assert client.get("/cart", headers=auth_headers(referrer)).json()["items"] == []
    assert client.post("/payment/confirm-wallet-order", json={"order_id": friend_order}, headers=auth_headers(referrer)).status_code in (400, 404)

    # It still needs an admin: it waits in Pending Verification and is not printable yet.
    pending = list_payments(client, headers, status="pending")
    record = next(item for item in pending["items"] if item["order_id"] == order_id)
    assert record["payment"]["method"] == "WALLET" and record["amount"] == 0 and record["wallet_amount"] == total
    assert client.post("/admin/batches", json={"order_ids": [order_id]}, headers=headers).status_code == 400

    approve(client, headers, order_id)
    assert wallet_of(client, referrer)["total_spent"] == total
    mine = next(order for order in client.get("/my-orders", headers=auth_headers(referrer)).json() if order["id"] == order_id)
    assert mine["status"] == "approved" and mine["total_amount"] == 0
    # ...and continues into the existing batch workflow.
    assert client.post("/admin/batches", json={"order_ids": [order_id]}, headers=headers).status_code == 200


def test_admin_reward_change_applies_to_new_referrals_only(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=20)
    referrer = register_customer(client, "changer")
    code = referral_code_of(client, referrer)
    _, first_order = referred_customer_order(client, code, "changefriend1", "UTR860000001", "9123400006")
    approve(client, headers, first_order)
    assert wallet_of(client, referrer)["available"] == 20

    updated = configure_referrals(client, headers, reward_amount=50)
    assert updated["reward_amount"] == 50 and updated["currency"] == "INR"
    assert client.get("/referrals/me", headers=auth_headers(referrer)).json()["program"]["reward_amount"] == 50
    _, second_order = referred_customer_order(client, code, "changefriend2", "UTR860000002", "9123400007")
    approve(client, headers, second_order)

    assert wallet_of(client, referrer)["available"] == 70
    rows = {row["referred"]["username"]: row for row in client.get("/admin/referrals", headers=headers).json()["items"]}
    assert rows["changefriend1"]["reward_amount"] == 20  # the earlier record was not silently changed
    assert rows["changefriend2"]["reward_amount"] == 50

    assert client.put("/admin/referral-config", json={"enabled": True, "reward_amount": 0}, headers=headers).status_code == 400
    assert client.put("/admin/referral-config", json={"enabled": True, "reward_amount": 5, "link_base_url": "batprint.in"}, headers=headers).status_code == 422
    config = client.put("/admin/referral-config", json={"enabled": True, "reward_amount": 5, "link_base_url": "https://batprint.in/", "description": "Invite a friend"}, headers=headers).json()
    assert config["link_base_url"] == "https://batprint.in"
    assert client.get("/referrals/me", headers=auth_headers(referrer)).json()["link"] == f"https://batprint.in/refer/{code}"


def test_reward_waits_for_delivery_when_the_admin_chooses_delivered(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=20, eligible_status="delivered")
    referrer = register_customer(client, "deliverref")
    _, order_id = referred_customer_order(client, referral_code_of(client, referrer), "deliverfriend", "UTR870000001", "9123400008")

    approve(client, headers, order_id)
    assert wallet_of(client, referrer)["available"] == 0  # approved, but not yet at the configured status
    assert client.post(f"/admin/orders/{order_id}/deliver", headers=headers).status_code == 200
    assert wallet_of(client, referrer)["available"] == 20
    assert client.post(f"/admin/orders/{order_id}/deliver", headers=headers).status_code == 200
    assert wallet_of(client, referrer)["available"] == 20  # repeating the delivery does not pay again


def test_minimum_order_value_and_reward_cap_are_enforced(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=20, min_order_amount=100000)
    referrer = register_customer(client, "capref")
    code = referral_code_of(client, referrer)
    _, small_order = referred_customer_order(client, code, "smallfriend", "UTR880000001", "9123400009")
    approve(client, headers, small_order)
    assert wallet_of(client, referrer)["available"] == 0  # order below the configured minimum: still pending
    assert client.get("/admin/referrals", headers=headers).json()["items"][0]["status"] == "pending"

    configure_referrals(client, headers, reward_amount=20, min_order_amount=0, max_reward_per_user=30)
    _, first = referred_customer_order(client, code, "capfriend1", "UTR880000002", "9123400010")
    _, second = referred_customer_order(client, code, "capfriend2", "UTR880000003", "9123400011")
    approve(client, headers, first)
    approve(client, headers, second)
    assert wallet_of(client, referrer)["available"] == 20
    held = next(row for row in client.get("/admin/referrals", headers=headers).json()["items"] if row["referred"]["username"] == "capfriend2")
    assert held["status"] == "eligible" and "maximum reward limit" in held["review_note"]

    credited = client.post(f"/admin/referrals/{held['id']}/review", json={"action": "credit", "reason": "Approved as an exception"}, headers=headers)
    assert credited.status_code == 200 and credited.json()["status"] == "rewarded"
    assert credited.json()["reviewed_by"] == "adminuser" and credited.json()["review_note"] == "Approved as an exception"
    assert wallet_of(client, referrer)["available"] == 40
    exception_txn = [t for t in reward_transactions(app_module, user_id_of(app_module, "capref")) if t.created_by == "adminuser"]
    assert len(exception_txn) == 1 and exception_txn[0].reason.startswith("Referral reward")
    assert client.post(f"/admin/referrals/{held['id']}/review", json={"action": "credit", "reason": "Again please"}, headers=headers).status_code == 409


def test_reversal_is_an_auditable_debit_that_keeps_the_original_credit(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers, reward_amount=30)
    referrer = register_customer(client, "reverser")
    _, order_id = referred_customer_order(client, referral_code_of(client, referrer), "reversefriend", "UTR890000001", "9123400012")
    approve(client, headers, order_id)
    referral = client.get("/admin/referrals", headers=headers).json()["items"][0]

    assert client.post(f"/admin/referrals/{referral['id']}/review", json={"action": "reverse", "reason": "ab"}, headers=headers).status_code == 422
    reversed_row = client.post(f"/admin/referrals/{referral['id']}/review", json={"action": "reverse", "reason": "Order was refunded"}, headers=headers)
    assert reversed_row.status_code == 200 and reversed_row.json()["status"] == "reversed"
    assert wallet_of(client, referrer)["available"] == 0 and wallet_of(client, referrer)["total_earned"] == 0
    assert client.post(f"/admin/referrals/{referral['id']}/review", json={"action": "reverse", "reason": "Order was refunded"}, headers=headers).status_code == 409

    db = app_module.SessionLocal()
    try:
        rows = db.query(app_module.models.WalletTransaction).filter_by(user_id=user_id_of(app_module, "reverser")).order_by(app_module.models.WalletTransaction.id).all()
        assert [(row.type, row.direction, row.status, row.amount_paise) for row in rows] == [
            ("referral_reward", "credit", "posted", 3000),
            ("reward_reversal", "debit", "posted", 3000),
        ]
        assert rows[1].created_by == "adminuser"
    finally:
        db.close()
    history = client.get("/referrals/my-history", headers=auth_headers(referrer)).json()["items"][0]
    assert history["status"] == "reversed" and history["reward_amount"] == 30


def test_referral_and_wallet_endpoints_are_protected(client, app_module):
    headers = admin_headers(client, app_module)
    configure_referrals(client, headers)
    customer = register_customer(client, "plaincustomer")

    for path in ("/referrals/me", "/referrals/my-history", "/wallet/balance", "/wallet/transactions"):
        assert client.get(path).status_code == 401, path
    assert client.post("/cart/wallet/preview", json={}).status_code == 401
    for path in ("/admin/referral-config", "/admin/referrals"):
        assert client.get(path, headers=auth_headers(customer)).status_code == 403, path
    assert client.put("/admin/referral-config", json={"enabled": True, "reward_amount": 999}, headers=auth_headers(customer)).status_code == 403
    assert client.post("/admin/referrals/1/review", json={"action": "credit", "reason": "let me in"}, headers=auth_headers(customer)).status_code == 403
    assert client.get("/admin/referral-config", headers=headers).json()["reward_amount"] == 20  # unchanged by the refused call

    # Users only ever see their own ledger, and nothing can credit a wallet through the customer API.
    other = register_customer(client, "othercustomer")
    assert client.get("/wallet/transactions", headers=auth_headers(other)).json()["total"] == 0
    assert client.post("/wallet/credit", json={"amount": 100}, headers=auth_headers(other)).status_code in (404, 405)
    assert client.get("/wallet/balance", headers=auth_headers(other)).json()["available"] == 0


def test_admin_can_link_a_banner_to_the_in_app_referral_page(client, app_module, monkeypatch):
    headers = admin_headers(client, app_module)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    monkeypatch.setattr(
        app_module,
        "upload_image_to_cloudinary",
        lambda _content, filename, folder: f"https://res.cloudinary.com/test/{folder}/{filename}",
    )
    created = client.post(
        "/admin/banners",
        files={"image": ("refer.png", png, "image/png")},
        data={"title": "Refer & Earn", "subtitle": "Invite friends. Earn rewards on successful orders.", "link": "/refer-and-earn", "clickable": "true", "active": "true"},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    assert created.json()["link"] == "/refer-and-earn" and created.json()["clickable"] is True  # not rewritten to https://...
    assert created.json()["image_url"].startswith("https://res.cloudinary.com/")
    public_response = client.get("/api/banners")
    assert public_response.headers["cache-control"] == "public, max-age=60, stale-while-revalidate=300"
    assert any(banner["link"] == "/refer-and-earn" for banner in public_response.json())

    external = client.post(
        "/admin/banners",
        files={"image": ("ext.png", png, "image/png")},
        data={"title": "Site", "link": "example.com/offer", "clickable": "true", "active": "true"},
        headers=headers,
    )
    assert external.json()["link"] == "https://example.com/offer"  # existing behaviour for outside links is unchanged



def test_admin_can_report_and_migrate_legacy_local_images_without_deleting_source(client, app_module, monkeypatch):
    headers = admin_headers(client, app_module)
    legacy_filename = "legacy-banner.png"
    legacy_path = app_module.UPLOAD_DIR / legacy_filename
    legacy_path.write_bytes(b"legacy-image")
    db = app_module.SessionLocal()
    try:
        db.add(app_module.models.Banner(id="legacy-banner", image_url=f"/uploads/{legacy_filename}", active=True))
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(
        app_module,
        "upload_image_to_cloudinary",
        lambda _content, filename, folder: f"https://res.cloudinary.com/test/{folder}/{filename}",
    )
    report = client.get("/admin/assets/local-image-report", headers=headers)
    assert report.status_code == 200
    assert report.json()["legacy_banner_count"] == 1

    migrated = client.post("/admin/assets/migrate-local-images", headers=headers)
    assert migrated.status_code == 200
    assert migrated.json()["migrated"]["banners"] == 1
    assert migrated.json()["source_files_retained"] is True
    assert legacy_path.exists()

    db = app_module.SessionLocal()
    try:
        assert db.query(app_module.models.Banner).filter_by(id="legacy-banner").one().image_url.startswith("https://res.cloudinary.com/")
    finally:
        db.close()
        legacy_path.unlink(missing_ok=True)
