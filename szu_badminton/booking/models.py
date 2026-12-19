from __future__ import annotations
from collections import deque

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class CourtSlot:
    """接口返回的一个可预约场地。"""

    wid: str
    time_slot: str
    start_time: str
    end_time: str
    court_name: str
    venue_name: str
    venue_code: str
    raw: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def display_name(self) -> str:
        if self.venue_name and self.venue_name not in self.court_name:
            return f"{self.venue_name}-{self.court_name}"
        return self.court_name or self.venue_name


@dataclass(frozen=True, slots=True)
class CandidatePlan:
    slots: tuple[CourtSlot, ...]
    category: int
    score: tuple[int, ...]
    description: str


@dataclass(slots=True)
class BookingRecord:
    time_slot: str
    court_name: str
    order_id: str
    status: str
    submitted_at: datetime
    confirmed_at: datetime | None = None
    payment_deadline: datetime | None = None
    origin: str = "created"
    status_checked_at: datetime | None = None
    server_time_at_submit: datetime | None = None
    reservation_date: str = ""
    payment_deadline_source: str = "estimated"
    role: str = "待核验"
    owner_id: str = ""
    role_evidence: str = ""


class TimingSamples(deque):
    """只保留近期样本，累计计数/均值/最大值仍覆盖整个任务。"""
    def __init__(self):
        super().__init__(maxlen=512)
        self.count = 0
        self.total = 0.0
        self.maximum = None

    def append(self, value):
        self.count += 1
        self.total += value
        self.maximum = value if self.maximum is None else max(self.maximum,value)
        super().append(value)


@dataclass(slots=True)
class RunMetrics:
    release_detected_at: datetime | None = None
    booking_started_at: datetime | None = None
    submitted_at: list[datetime] = field(default_factory=list)
    confirmed_at: datetime | None = None
    probes: int = 0
    query_ms: TimingSamples = field(default_factory=TimingSamples)
    detection_to_submit_ms: float | None = None
    order_confirmation_ms: list[float] = field(default_factory=list)
    verification_query_ms: TimingSamples = field(default_factory=TimingSamples)
    confirmed_order_ids: set[str] = field(default_factory=set)
    detected_tick: float | None = None

    def mark_submit(self, submitted_at: datetime, tick: float) -> None:
        if self.detection_to_submit_ms is None and self.detected_tick is not None:
            self.detection_to_submit_ms = round((tick - self.detected_tick) * 1000, 3)
            self.booking_started_at = submitted_at
        self.submitted_at.append(submitted_at)

    def as_dict(self) -> dict[str, Any]:
        def fmt(value: datetime | None) -> str | None:
            return value.isoformat(timespec="milliseconds") if value else None

        return {
            "release_detected_at": fmt(self.release_detected_at),
            "booking_started_at": fmt(self.booking_started_at),
            "submitted_at": [fmt(x) for x in self.submitted_at],
            "confirmed_at": fmt(self.confirmed_at),
            "probes": self.probes,
            "query_count": self.query_ms.count,
            "query_mean_ms": round(self.query_ms.total / self.query_ms.count, 3) if self.query_ms.count else None,
            "query_max_ms": round(self.query_ms.maximum, 3) if self.query_ms.count else None,
            "detection_to_submit_ms": self.detection_to_submit_ms,
            "order_confirmation_ms": list(self.order_confirmation_ms),
            "verification_query_ms": list(self.verification_query_ms),
        }

    def record_confirmations(self, records: list[BookingRecord]) -> None:
        """提交到真实订单回显才算确认，不能用单次查询耗时代替。"""
        for record in records:
            if record.origin != "created" or not record.confirmed_at or record.order_id in self.confirmed_order_ids:
                continue
            self.confirmed_order_ids.add(record.order_id)
            self.order_confirmation_ms.append(round(max(0, (record.confirmed_at - record.submitted_at).total_seconds() * 1000), 3))
            self.confirmed_at = record.confirmed_at
