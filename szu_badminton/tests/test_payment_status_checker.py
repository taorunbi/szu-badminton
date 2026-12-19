import asyncio
from datetime import datetime

from booking.models import BookingRecord
from booking.payment_checker import PaymentStatusChecker
from booking.verifier import normalize_booking_status, pick_status_text
from config.settings import AppSettings, CHINA_TZ


class FakeLogger:
    def info(self, *_args):
        pass


class FakeBrowser:
    def __init__(self):
        self.closed = False
        self.saved = False

    async def start(self):
        return object()

    async def save_state(self):
        self.saved = True

    async def close(self):
        self.closed = True


class FakeLogin:
    async def ensure_login(self, _page):
        return None


class FakeVerifier:
    async def refresh_one(self, record):
        record.status = "已支付"
        return record


def make_record() -> BookingRecord:
    return BookingRecord(
        time_slot="19:00-20:00",
        court_name="B6",
        order_id="order-paid",
        status="待支付",
        submitted_at=datetime.now(CHINA_TZ),
        reservation_date="2026-09-20",
    )


def test_status_normalization_accepts_school_paid_wording():
    assert normalize_booking_status("已支付") == "已支付"
    assert normalize_booking_status("支付成功") == "已支付"
    assert normalize_booking_status("未支付") == "未支付"
    assert normalize_booking_status("已预约", "0") == "未支付"
    assert normalize_booking_status("已预约", "1") == "已支付"
    assert normalize_booking_status("已预约", "") is None
    assert normalize_booking_status("已预约", None) is None
    assert normalize_booking_status("已预约", "2") is None
    assert normalize_booking_status("已过期") == "已过期"


def test_status_fallback_ignores_cancel_action_and_finds_paid_cell():
    cells = [("订单号 123", False), ("已支付", False), ("取消预约", True)]

    assert pick_status_text(cells) == "已支付"


def test_stopped_task_payment_check_reopens_and_closes_browser():
    async def scenario():
        browser = FakeBrowser()
        checker = PaymentStatusChecker(
            AppSettings(),
            FakeLogger(),
            browser_factory=lambda *_args: browser,
            login_factory=lambda *_args: FakeLogin(),
            verifier_factory=lambda *_args: FakeVerifier(),
        )
        record = make_record()

        updated = await checker.check(record)

        assert updated.status == "已支付"
        assert browser.saved is True
        assert browser.closed is True

    asyncio.run(scenario())
