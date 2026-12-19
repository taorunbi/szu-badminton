import asyncio
from datetime import datetime, timedelta

from booking.models import BookingRecord
from booking.order_monitor import OrderMonitor
from config.settings import CHINA_TZ


class FakeLogger:
    def warning(self, *_args):
        pass


class FakeVerifier:
    def __init__(self):
        self.calls = 0
        self.active = 0
        self.max_active = 0

    async def refresh_one(self, record):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.calls += 1
        self.active -= 1
        if self.calls >= 2:
            record.status = "已支付"


def make_record(order_id: str = "1") -> BookingRecord:
    now = datetime.now(CHINA_TZ)
    return BookingRecord(
        time_slot="19:00-20:00",
        court_name="B6",
        order_id=order_id,
        status="待支付",
        submitted_at=now,
        payment_deadline=now + timedelta(minutes=45),
    )


def test_monitor_never_overlaps_same_order_requests():
    async def scenario():
        verifier = FakeVerifier()
        record = make_record()
        monitor = OrderMonitor(record, verifier, FakeLogger(), lambda _record: None, poll_interval=0.01)
        monitor.start()
        for _ in range(100):
            if record.status == "已支付":
                break
            await asyncio.sleep(0.01)
        await monitor.stop()
        assert verifier.calls >= 2
        assert verifier.max_active == 1
        assert record.status == "已支付"

    asyncio.run(scenario())


def test_paid_order_keeps_polling_until_cancelled():
    class PaidThenCancelledVerifier(FakeVerifier):
        async def refresh_one(self, record):
            self.calls += 1
            if self.calls >= 3:
                record.status = "取消预约"

    async def scenario():
        verifier = PaidThenCancelledVerifier()
        record = make_record("paid-then-cancelled")
        record.status = "已支付"
        record.payment_deadline = None
        updates = []
        monitor = OrderMonitor(record, verifier, FakeLogger(), updates.append, poll_interval=0.01)
        monitor.start()
        await asyncio.wait_for(monitor._task, timeout=1)
        assert verifier.calls == 3
        assert record.status == "取消预约"
        assert updates[-1].status == "取消预约"

    asyncio.run(scenario())


def test_expired_order_finishes_only_after_school_confirmation():
    class ExpiredVerifier(FakeVerifier):
        async def refresh_one(self, record):
            self.calls += 1
            record.status = "已超时"

    async def scenario():
        verifier = ExpiredVerifier()
        record = make_record("2")
        record.payment_deadline = datetime.now(CHINA_TZ) - timedelta(seconds=1)
        monitor = OrderMonitor(record, verifier, FakeLogger(), lambda _record: None, poll_interval=0.01)
        monitor.start()
        await asyncio.wait_for(monitor._task, timeout=1)
        assert verifier.calls == 1
        assert "已超时" in record.status

    asyncio.run(scenario())


def test_manual_refresh_uses_same_lock_and_publishes_paid_status():
    async def scenario():
        verifier = FakeVerifier()
        record = make_record("manual-check")
        updates = []
        monitor = OrderMonitor(record, verifier, FakeLogger(), updates.append, poll_interval=60)

        await monitor.refresh_now()
        await monitor.refresh_now()

        assert verifier.max_active == 1
        assert record.status == "已支付"
        assert updates[-1].status == "已支付"

    asyncio.run(scenario())
