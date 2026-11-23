"""시간대 처리 규칙.

- 모든 표시는 Asia/Seoul(KST) 기준.
- DB에는 시각을 ISO 8601 문자열 + KST 오프셋으로 저장한다
  (예: 2026-10-21T09:17:00+09:00). 초 단위까지 저장한다.
- 날짜(work_date)는 YYYY-MM-DD 문자열로 저장한다.
- 다른 시간대의 시각은 저장 전에 KST로 변환한다.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def today_kst() -> date:
    return now_kst().date()


def to_kst(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return to_kst(dt).replace(microsecond=0).isoformat()


def from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return to_kst(datetime.fromisoformat(value))


def date_str(d: date) -> str:
    return d.isoformat()


def fmt_hm(dt: datetime | None) -> str:
    return to_kst(dt).strftime("%H:%M") if dt else "--:--"
