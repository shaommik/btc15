"""
signal.py — Signal generation for BTC15 paper trader.
The only signal used: feat_confirm_direction (validated 59.7% win rate).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import List
import pytz


class Signal(Enum):
    UP   = "UP"
    DOWN = "DOWN"
    SKIP = "SKIP"


@dataclass
class Candle:
    open_time: int   # unix ms
    open:   float
    high:   float
    low:    float
    close:  float
    volume: float

    @property
    def direction(self) -> int:
        """1 if close > open, -1 if close < open, 0 if equal."""
        if self.close > self.open:
            return 1
        if self.close < self.open:
            return -1
        return 0

    @property
    def body_pct(self) -> float:
        """abs(close - open) / open"""
        if self.open == 0.0:
            return 0.0
        return abs(self.close - self.open) / self.open


def generate_signal(confirm_candle: Candle) -> Signal:
    """
    The validated signal: feat_confirm_direction.

    If the second 1-min candle of the window (the confirmation candle)
    closes higher than it opened → UP.
    Closes lower → DOWN.
    Equal → SKIP.

    No threshold filter — direction alone was what was validated.
    """
    d = confirm_candle.direction
    if d == 1:
        return Signal.UP
    if d == -1:
        return Signal.DOWN
    return Signal.SKIP


def window_start_times_today(timezone_name: str = "America/New_York") -> List[datetime]:
    """
    Returns all 15-min window open times for today in the given timezone,
    as UTC-aware datetimes.

    Windows open at :00, :15, :30, :45 of every hour.
    """
    tz = pytz.timezone(timezone_name)
    now_local = datetime.now(tz)
    midnight_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    times = []
    for hour in range(24):
        for minute in (0, 15, 30, 45):
            dt_local = midnight_local + timedelta(hours=hour, minutes=minute)
            times.append(dt_local.astimezone(timezone.utc))

    return times


def current_window_start(now_utc: datetime) -> datetime:
    """
    Returns the most recent :00/:15/:30/:45 boundary at or before now_utc.
    Result is UTC-aware.
    """
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    minute = now_utc.minute
    floored_minute = (minute // 15) * 15
    return now_utc.replace(minute=floored_minute, second=0, microsecond=0)


def confirmation_candle_time(window_start: datetime) -> datetime:
    """
    The confirmation candle is the SECOND 1-min candle of the window.
    It opens at window_start + 1 minute and closes at window_start + 2 minutes.
    Returns the open time (window_start + 1 min) as a UTC-aware datetime.
    """
    if window_start.tzinfo is None:
        window_start = window_start.replace(tzinfo=timezone.utc)
    return window_start + timedelta(minutes=1)
